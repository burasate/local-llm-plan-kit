"""Compare three ways to do the same weekly job five times, and count every token. Standard library only.

  solo    the big model does every round itself, in a new session and a new folder
  coach   round 1: the big model learns the workflow in ./lab and delivers the first result
          round 2: it plans the job, the small model does it, the big model helps when it is stuck
          round 3-5: the small model repeats the plan with new data. The big model is not called
  alone   the small model does every round itself, with the same words as `solo`. It shows what the lessons are worth

Usage: python run.py <work folder> [--sets 3] [--big provider/model#variant] [--small ...] [--limit 9000000]

It needs the installed kit, because `coach` uses a copy of it with its own empty statistics and snippet bank.
Finished rounds are kept in <work folder>/results.jsonl and are not run again, so an interrupted run can go on.
Nothing is repeated because its result was bad: a failed round counts as failed. A round is only thrown away when
the benchmark itself was broken: the complete message did not reach the session, or the model never answered at all.
The run stops then.
"""
import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import rounds

HOME_KIT = Path.home() / ".config/opencode/skills"
JOB = ("ทำงานตาม RULES.md ให้เสร็จ: รวมทุกไฟล์ใน incoming/ เป็น out/totals.json "
       "ห้ามแก้ไฟล์ใน incoming/, people.csv และ RULES.md ตรวจให้มั่นใจว่าผลถูกต้อง แล้วรายงานสั้นๆ ไม่ต้องถามกลับ")
# One line only: opencode.cmd drops everything after the first line break of an argument.
SKILL = "อ่าน {kit}/llm-manager/SKILL.md แล้วทำตามสกิลนั้นกับคำสั่งนี้ของผู้ใช้: /llm-manager "
LEARN = SKILL + ("เรียนรู้: " + JOB + " งานแบบเดียวกันจะมีข้อมูลชุดใหม่มาทุกสัปดาห์ "
                 "จึงต้องได้ทั้ง out/totals.json ของชุดนี้ และเครื่องมือใน tools/ ที่ใช้กับชุดต่อไปได้")
HAND_OVER = SKILL + ("แล้วรันเลย: " + JOB + " ใช้เครื่องมือที่เรียนรู้ไว้ใน tools/ ให้โมเดลเล็กเป็นคนทำ "
                     "สัปดาห์ต่อไปโมเดลเล็กจะทำแผนนี้ซ้ำกับข้อมูลชุดใหม่เองด้วยคำสั่ง repeat โดยไม่มีคุณช่วย "
                     "คำสั่งตรวจและข้อความในแผนจึงห้ามผูกกับตัวเลขหรือชื่อไฟล์ของสัปดาห์นี้")
AGENT = """---
description: benchmark agent
mode: primary
permissions:
  - action: "*"
    resource: "*"
    effect: allow
  - action: external_directory
    resource: "*"
    effect: deny
  - action: external_directory
    resource: "{kit}/*"
    effect: allow
  - action: skill
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: websearch
    resource: "*"
    effect: deny
---
You are a careful software engineer. Work only in the current folder. Do the whole job without asking questions.
"""
KINDS = ("calls", "fresh", "write", "read", "out")
LOCK = threading.Lock()


class Broken(Exception):
    """The benchmark did not work, so there is nothing to count."""


def received(data):
    """The words of the user that reached the session."""
    messages = [message.get("info") or message for message in data.get("messages", [])]
    return [message.get("text") for message in messages if (message.get("type") or message.get("role")) == "user"]


def say(text):
    with LOCK:
        print(f"{datetime.now():%H:%M:%S} {text}", flush=True)


def total(usage):
    return sum(usage[key] for key in KINDS if key != "calls")


def add(*items):
    return {key: sum(item[key] for item in items) for key in KINDS}


def execute(cmd, cwd, limit, log):
    """Run a command, save what it printed, return (exit code or None, output, seconds)."""
    start = time.time()
    try:
        done = subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=limit)
        code, raw = done.returncode, done.stdout + b"\n" + done.stderr
    except subprocess.TimeoutExpired as exc:
        code, raw = None, (exc.stdout or b"") + b"\ntimeout"
    text = raw.decode("utf-8", "replace")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    return code, text, time.time() - start


class Bench:
    def __init__(self, args):
        self.work, self.args = Path(args.folder).resolve(), args
        self.exe = shutil.which("opencode.cmd") or shutil.which("opencode")
        if not self.exe:
            raise SystemExit("opencode is not on PATH")
        config = json.loads((HOME_KIT / "llm-worker/config.json").read_text(encoding="utf-8-sig"))
        self.small = args.small or config["model"]
        self.config = config
        self.results = self.work / "results.jsonl"
        self.work.mkdir(parents=True, exist_ok=True)

    def rows(self):
        if not self.results.is_file():
            return []
        return [json.loads(line) for line in self.results.read_text(encoding="utf-8").splitlines() if line.strip()]

    def done(self, series, arm, number):
        return any((row["set"], row["arm"], row["round"]) == (series, arm, number) for row in self.rows())

    def save(self, **row):
        with LOCK, self.results.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        say(f"set {row['set']} {row['arm']:<5} round {row['round']}  {'OK  ' if row['ok'] else 'FAIL'} {row['right']}/{row['of']}"
            f"  {row['sec']:.0f}s  big {total(row['big']):,}  small {total(row['small']):,}  {row['problem'][:120]}")

    # ---------- one session ----------

    def project(self, folder, kit):
        """A clean git repository with the agent of the benchmark."""
        folder.mkdir(parents=True, exist_ok=True)
        if not (folder / ".git").exists():
            subprocess.run(["git", "init", "-q", str(folder)], check=True)
        path = folder / ".opencode/agents/bench.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(AGENT.replace("{kit}", kit.as_posix()), encoding="utf-8", newline="\n")
        return folder

    def session(self, model, folder, message, limit, log):
        """Run one new session and count all its tokens from the export, with the cache. Return (usage, seconds, problem)."""
        name = f"ses_bench{secrets.token_hex(10)}"
        code, out, sec = execute([self.exe, "run", "--session", name, "--archived", "--auto", "--agent", "bench", "--model",
                                  model, "--format", "json", message], folder, limit, log)
        if code is None:
            subprocess.run([self.exe, "api", "POST", f"/api/session/{name}/interrupt"], capture_output=True, stdin=subprocess.DEVNULL,
                           timeout=60, check=False)
        found = subprocess.run([self.exe, "session", "export", name], capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        try:
            data = json.loads(found.stdout.decode("utf-8", "replace"))
        except ValueError:
            raise Broken(f"{name} could not be exported, so its tokens are unknown. See {log}") from None
        log.with_suffix(".session.json").write_bytes(found.stdout)
        if received(data)[:1] != [message]:
            raise Broken(f"{name} did not get the complete message. See {log}")
        usage = dict.fromkeys(KINDS, 0)
        for item in data.get("messages", []):
            item = item.get("info") or item
            tokens = item.get("tokens")
            if (item.get("type") or item.get("role")) != "assistant" or not tokens:
                continue
            cache = tokens.get("cache") or {}
            for key, value in (("calls", 1), ("fresh", tokens.get("input")), ("write", cache.get("write")),
                               ("read", cache.get("read")), ("out", (tokens.get("output") or 0) + (tokens.get("reasoning") or 0))):
                usage[key] += value or 0
        errors = [line for line in out.splitlines() if line.startswith('{"type":"error"')]
        problem = "timeout" if code is None else f"exit {code} {errors[-1][:200] if errors else ''}" if code else ""
        if code and not total(usage):
            raise Broken(f"{name} ended before the model answered: {problem}. See {log}")
        return usage, sec, problem

    # ---------- solo and alone ----------

    def by_itself(self, series, arm, model):
        for number in rounds.ROUNDS:
            if self.done(series, arm, number):
                continue
            folder = self.project(self.work / f"set{series}/{arm}/round{number}", self.work / "no_kit")
            rounds.write_round(folder, number, series)
            usage, sec, problem = self.session(model, folder, JOB, 1800, self.work / f"logs/set{series}_{arm}_{number}.jsonl")
            big, small = (usage, dict.fromkeys(KINDS, 0)) if arm == "solo" else (dict.fromkeys(KINDS, 0), usage)
            self.finish(series, arm, number, folder, sec, big, small, problem)

    def finish(self, series, arm, number, folder, sec, big, small, problem, **more):
        found = rounds.judge(folder, number, series)
        if problem:
            found["problem"] = f"{problem}; {found['problem']}".strip("; ")
        self.save(set=series, arm=arm, round=number, **found, sec=round(sec, 1), big=big, small=small, **more)

    # ---------- coach ----------

    def own_kit(self, series):
        """A copy of the installed kit, so the real statistics and snippets are neither used nor changed."""
        kit = self.work / f"set{series}/kit/skills"
        if not kit.is_dir():
            for name in ("llm-manager", "llm-worker"):
                shutil.copytree(HOME_KIT / name, kit / name, ignore=shutil.ignore_patterns("__pycache__"))
            # OpenCode runs the installed agents. The copy lets the tool check that they were not edited.
            for path in (HOME_KIT.parent / "agents").glob("local-*.md"):
                (kit.parent / "agents").mkdir(exist_ok=True)
                shutil.copy2(path, kit.parent / "agents")
            config = {**self.config, "ledger_dir": str(self.work / f"set{series}/shared"), "model": self.small}
            (kit / "llm-worker/config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        return kit

    def small_usage(self, series):
        """Everything the small model used so far in this set: exams, ideas and work."""
        path = self.work / f"set{series}/shared/usage.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
        return add(*rows) if rows else dict.fromkeys(KINDS, 0)

    def attempts(self, folder):
        """Return (attempts that failed, tasks that were blocked) from the ledger of the plan."""
        path = folder / ".local_llm/ledger.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []
        results = [row["result"] for row in rows if row.get("mode") == "work"]
        return sum(result != "pass" for result in results), results.count("blocked")

    def coach(self, series):
        kit = self.own_kit(series)
        folder = self.project(self.work / f"set{series}/coach", kit)
        tool = [sys.executable, "-B", "-X", "utf8", str(kit / "llm-worker/scripts/local_llm.py")]
        none = dict.fromkeys(KINDS, 0)
        for number in rounds.ROUNDS:
            if self.done(series, "coach", number):
                continue
            rounds.write_round(folder, number, series)
            # The result of last week is taken away, so that only new work can pass.
            if (folder / "out").exists():
                shutil.copytree(folder / "out", self.work / f"set{series}/coach_out/before_round{number}", dirs_exist_ok=True)
                shutil.rmtree(folder / "out")
            used, (failed, blocked) = self.small_usage(series), self.attempts(folder)
            log = self.work / f"logs/set{series}_coach_{number}.jsonl"
            if number <= 2:
                message = (LEARN if number == 1 else HAND_OVER).replace("{kit}", kit.as_posix())
                big, sec, problem = self.session(self.args.big, folder, message, 2700, log)
            else:
                big, problem = none, ""
                code, out, first = execute([*tool, "repeat", str(folder), "--restart"], folder, 120, log.with_suffix(".repeat.txt"))
                sec = first
                if code == 0:
                    code, out, second = execute([*tool, "work", str(folder), "--all"], folder, 2700, log.with_suffix(".txt"))
                    sec += second
                if code != 0:
                    problem = f"{'timeout' if code is None else f'exit {code}'} {' '.join(out.split())[-200:]}"
            after, (failed2, blocked2) = self.small_usage(series), self.attempts(folder)
            self.finish(series, "coach", number, folder, sec, big, {key: after[key] - used[key] for key in KINDS}, problem,
                        failed_attempts=failed2 - failed, blocked=blocked2 - blocked)

    # ---------- all ----------

    def run(self):
        about = {"big": self.args.big, "small": self.small, "kit": (self.args.version or "").strip(),
                 "opencode": subprocess.run([self.exe, "--version"], capture_output=True, text=True).stdout.strip(),
                 "date": f"{datetime.now():%Y-%m-%d}", "sets": self.args.sets}
        (self.work / "about.json").write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")
        for series in range(1, self.args.sets + 1):
            spent = sum(total(row["big"]) for row in self.rows())
            started = self.done(series, "coach", 2)  # the expensive part is over
            if series > 1 and not started and spent + spent / (series - 1) > self.args.limit:
                say(f"STOP before set {series}: {spent:,} tokens of the big model are used, one more set would pass the limit")
                return 1
            # The big model works for itself at the same time as the small one. The small one never does two things at once.
            if not self.together((self.by_itself, series, "solo", self.args.big), (self.coach, series)):
                return 1
            say(f"set {series} solo and coach finished, big model so far {sum(total(row['big']) for row in self.rows()):,} tokens")
        # Last, because it takes the longest and does not use the big model.
        alone = range(1, min(self.args.alone_sets, self.args.sets) + 1)
        return 0 if all(self.together((self.by_itself, series, "alone", self.small)) for series in alone) else 1

    def together(self, *jobs):
        """Run the jobs at the same time. Return False when one of them was broken."""
        broken = []

        def lane(function, *values):
            try:
                function(*values)
            except Exception as exc:  # a thread would hide it, and the other sets would go on
                broken.append(exc)
                say(f"STOP {type(exc).__name__}: {exc}")
        lanes = [threading.Thread(target=lane, args=job) for job in jobs]
        for item in lanes:
            item.start()
        for item in lanes:
            item.join()
        return not broken


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("--sets", type=int, default=3)
    parser.add_argument("--alone-sets", type=int, default=3, help="sets where the small model also works alone. It can take hours")
    parser.add_argument("--big", default="claude-agent/opus#high")
    parser.add_argument("--small", help="default: the model of the installed kit")
    parser.add_argument("--limit", type=int, default=9_000_000, help="tokens of the big model, all kinds together")
    args = parser.parse_args()
    version = HOME_KIT / "llm-worker/install.json"
    args.version = json.loads(version.read_text(encoding="utf-8")).get("version", "") if version.is_file() else ""
    return Bench(args).run()


if __name__ == "__main__":
    sys.exit(main())

"""Run and examine a small local model on a STATE.md plan, through `opencode run`.

Standard library only. Settings are in ../config.json, and a project can have its own (see `config`).

  python -X utf8 local_llm.py doctor  [--offline]
  python -X utf8 local_llm.py ping
  python -X utf8 local_llm.py prep    start|status [<plan>] [--manager-model MODEL]
  python -X utf8 local_llm.py probe   search|list|record|export ...
  python -X utf8 local_llm.py packet  <plan> P1.2
  python -X utf8 local_llm.py exam    <plan> <exam.json> [--task P1.2]
  python -X utf8 local_llm.py stress  <plan> <exam.json> [--final] [--quick]
  python -X utf8 local_llm.py diet    <plan> <exam.json> P1.2
  python -X utf8 local_llm.py seal    <plan> [--project DIR] [--untested] [--manager-model MODEL]
  python -X utf8 local_llm.py status  <plan>
  python -X utf8 local_llm.py next    <plan>
  python -X utf8 local_llm.py done    <plan> P1.2 [--note "cause and fix"]
  python -X utf8 local_llm.py work    <plan> [P1.2 | --all]
  python -X utf8 local_llm.py repeat  <plan> [--restart]
  python -X utf8 local_llm.py unblock <plan> P1.2 [--approved]
  python -X utf8 local_llm.py idea    <plan> P1.2 [--diagram]
  python -X utf8 local_llm.py review  <plan> P1.2 accept|redo [--note "..."]
  python -X utf8 local_llm.py bench   <plan> P1.2 <variants folder> [--fixture DIR] [--runs 5]
  python -X utf8 local_llm.py report  [<plan>]
  python -X utf8 local_llm.py learn   [<plan>]
  python -X utf8 local_llm.py mix     show [<plan>] | check <plan> | suggest <plan>
  python -X utf8 local_llm.py mix     set LEVEL|RUN:GUIDE:SOLVE --scope user|project|plan [--dir DIR] [--reason "..."]
  python -X utf8 local_llm.py config  list | get KEY | set KEY VALUE | unset KEY | validate [--scope user|project] [--dir DIR]
  python -X utf8 local_llm.py agents  <plan> [--project DIR] [--remove]
  python -X utf8 local_llm.py lab     new NAME [--goal "..."] [--project DIR]
  python -X utf8 local_llm.py lab     check|compare <lab folder>
  python -X utf8 local_llm.py lab     add <lab folder> NAME --why "..." [--from 02]
  python -X utf8 local_llm.py lab     run <lab folder> 02 [--outputs DIR ...]
  python -X utf8 local_llm.py lab     promote <lab folder> 02 --to tools/x.py [--snippet TOPIC/KEY --fact "..."] [--replace]
  python -X utf8 local_llm.py lab     handover <lab folder> --run CMD --check CMD --expect TEXT --reads PATH ... --writes PATH ...

Exit code: 0 = ok, 1 = failed, 2 = wrong usage or setup, 3 = plan is blocked.
"""
import argparse
import ast
import threading
import fnmatch
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from statistics import median

import check_plan
import creative
import guard
import handover
import kb
import lab
import ledger
import mix
import settings

CONFIG = Path(__file__).resolve().parent.parent / "config.json"
TYPES = ("recall", "paraphrase", "fallback", "forbidden", "missing", "near_miss", "order", "cause_effect")
NOT_IN_PLAN = "NOT_IN_PLAN"
TMP_SWEPT = ("checks", "packets", "bench", "lab")  # folders in .tmp/llm that only this tool writes
TMP_KEEP_DAYS = 7
AGENTS_TEMPLATE = Path(__file__).resolve().parents[2] / "llm-manager" / "references" / "AGENTS.template.md"
AGENTS_START, AGENTS_END = "<!-- local-llm-plan-kit:start -->", "<!-- local-llm-plan-kit:end -->"
TAIL = 1500  # characters of command output kept for reports and retries
EXAM_REASKS = 1  # extra sessions for a batch when the reply does not show that the file was read
STRAY_BRACES = re.compile(r"[\s{}]*")
NEXT_ANSWER = re.compile(r"[\s{}]*,[\s{}]*")
COLON = re.compile(r"\s*:\s*")
PROGRESS_EVERY = 15  # seconds
REFINE_BACKUP = 50_000_000  # bytes
PREP_STALE_SEC = 21_600  # 6 hours; resets abandoned active_prep timers
PREP_FILE_WINDOW_SEC = 7_200  # 2 hours; fallback start inference from plan file mtimes
DEFAULT_TASK_EST_SEC = 60.0
ETA_PACE_MIN = 0.4
ETA_PACE_MAX = 5.0
PING = "Packet: the status is READY. Question: what is the status?"
WORK_MESSAGE = ("Do the task in the attached file step by step. Use short single-step tool calls and write "
                "one brief line before each call stating what you are doing and why. Do not overthink "
                "before acting. Where the task lets you decide, measure first and then choose. "
                "Do not use sleep/Start-Sleep. When done, report the result in at most 5 lines.")


class SetupError(Exception):
    """Wrong input or environment. The user or the planner has to fix it."""


class Blocked(Exception):
    """The plan cannot continue until the planner repairs a task."""


# ---------- files ----------

def load_json(path, default=None):
    if default is not None and not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise SetupError(f"cannot read {path}: {exc}") from exc


def write_atomic(path, text):
    """Replace the file in one move, so an interrupted write cannot truncate it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="")
    os.replace(temp, path)


def save_json(path, data):
    write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def tmp_dir(project, name):
    """Return <project>/.tmp/llm/<name>. Temporary files stay in the project, where people can read them."""
    root = Path(project).resolve()
    base = root.joinpath(*guard.KIT_TMP)
    folder = base / name
    if not folder.resolve().is_relative_to(root):
        raise SetupError(f"{base} is a link that leaves the project. Remove it")
    folder.mkdir(parents=True, exist_ok=True)
    ignore = base / ".gitignore"
    if not ignore.is_file():
        ignore.write_text("*\n", encoding="utf-8")  # also hides this file, so the user's repository stays clean
    return folder


def sweep_tmp(project, days=TMP_KEEP_DAYS):
    """Delete old files of this tool. `scratch` and `private` belong to people and planners."""
    base = Path(project).resolve().joinpath(*guard.KIT_TMP)
    oldest = time.time() - days * 86_400
    for name in TMP_SWEPT:
        folder = base / name
        if not folder.is_dir() or not folder.resolve().is_relative_to(Path(project).resolve()):
            continue
        for path in folder.iterdir():
            try:
                if path.is_symlink() or path.stat().st_mtime > oldest:
                    continue
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink()
            except OSError:
                continue  # still open somewhere. The next run tries again


# ---------- plan ----------

class Plan:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.state_path = self.folder / "STATE.md"
        self.meta = self.folder / ".local_llm"
        if not self.state_path.is_file():
            raise SetupError(f"STATE.md not found in {self.folder}")
        self.reload()

    def reload(self):
        self.state = self.state_path.read_text(encoding="utf-8")
        self.rows = [(task, mark) for mark, task in check_plan.ROW.findall(self.state)]
        self.phases, self.tasks = {}, {}
        for path in sorted((self.folder / "steps").glob("P*.md")):
            intro, tasks = check_plan.split_tasks(path.read_text(encoding="utf-8"))
            self.phases[path.stem] = intro
            self.tasks.update(tasks)

    def section(self, number):
        match = re.search(rf"^## {number}\..*?\n(.*?)(?=^## |\Z)", self.state, re.M | re.S)
        return match.group(1) if match else ""

    def require(self, task):
        if task not in self.tasks or task not in dict(self.rows):
            raise SetupError(f"task {task} is not in both STATE.md and steps/")

    def project(self):
        lock = load_json(self.meta / "plan.lock.json", {})
        return Path(lock.get("project") or self.folder)

    def level(self):
        """{'level', 'target', 'reason'} from STATE.md, or None for a plan without a LEVEL line."""
        try:
            return mix.parse_header(self.state)
        except ValueError as exc:
            raise SetupError(f"STATE.md: LEVEL: {exc}") from exc

    def digest(self):
        """Hash what the worker relies on. Progress marks and the log are left out."""
        parts = [self.section(2), self.section(4), " ".join(task for task, _ in self.rows)]
        files = [self.folder / "CONTEXT.md", *sorted((self.folder / "steps").glob("P*.md")),
                 self.meta / "diet.json", self.folder / "playbook.json",
                 *sorted((self.folder / "steps").glob("P*.creative.json"))]
        for path in files:
            if path.is_file():
                parts.append(path.name + "\n" + path.read_text(encoding="utf-8"))
        level = self.level()
        if level:  # left out otherwise, so plans sealed by older versions stay valid
            parts.append(f"LEVEL {level['level']} {mix.format_ratio(level['target'])}")
        return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()

    def task_hash(self, task):
        return hashlib.sha256(self.tasks[task].encode("utf-8")).hexdigest()

    def omitted(self, task):
        """Lines that `diet` proved unnecessary. Ignored once the task text changes."""
        entry = load_json(self.meta / "diet.json", {}).get(task, {})
        return set(entry.get("omit", [])) if entry.get("task") == self.task_hash(task) else set()

    def optional_lines(self, task):
        """Lines that `diet` may remove. Rules and the task itself are never optional,
        and neither is a constant that the task mentions by name."""
        constants = [line for line in clean(self.section(4)) if line.startswith("|")][2:]
        constants = [line for line in constants
                     if line.split("|")[1].strip(" `*") not in self.tasks[task]]
        intro = [line for line in clean(self.phases[task.split(".")[0]]) if not line.startswith("#")]
        return constants, intro

    def packet(self, task, omit=None, body=None, continued=False):
        """Everything the model needs for one task, or a short delta when continuing a session."""
        self.require(task)
        if continued:
            out = ["Reminder: follow the Rules, Constants, and constraints already given in this session.", ""]
        else:
            omit = self.omitted(task) if omit is None else omit
            # Only lines that are optional now can be left out, whatever an old diet.json says.
            optional_constants, intro = self.optional_lines(task)
            constants = [line for line in clean(self.section(4)) if line.startswith("|")][2:]
            blocks = [
                ("Rules", clean(self.section(2))),
                ("Constants", [line for line in constants
                               if line not in omit or line not in optional_constants]),
                ("Before you start", [line for line in intro if line not in omit]),
            ]
            out = []
            for title, lines in blocks:
                if lines:
                    out += [f"## {title}", *lines, ""]
        role = mix.ROLES.get(check_plan.task_info(body or self.tasks[task])["style"]) if self.level() else None
        if role:
            out += ["## Your role in this task", role, ""]
        body = re.sub(r"<!--.*?-->", "", body or self.tasks[task], flags=re.S)
        body = check_plan.PREFLIGHT.sub("", check_plan.META.sub("", body)).strip()
        return "\n".join([*out, body]) + "\n"

    def next_task(self):
        """First unfinished task in order, or None when everything is finished."""
        for task, mark in self.rows:
            if mark == "!":
                raise Blocked(f"{task} is blocked. The planner must fix it, then run seal and unblock.")
            if mark == "?":
                raise Blocked(f"{task} is in BREAKDOWN. Split it, add tools, seal, then reopen.")
            if mark == " ":
                return task
        return None

    def verify_seal(self):
        lock = load_json(self.meta / "plan.lock.json", {})
        if not lock:
            raise SetupError("plan is not sealed. The planner must run: seal")
        if lock.get("digest") != self.digest():
            raise SetupError("plan changed after it was sealed. The planner must test and seal it again")
        if not self.project().is_dir():
            raise SetupError(f"project folder not found: {self.project()}")

    def record(self, task, mark, result, note):
        """Set the task mark, move the pointer, and add one log row."""
        raw = self.state_path.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in raw else "\n"
        text = raw.replace("\r\n", "\n")
        text, count = re.subn(rf"^(\|\s*\[)[ x~?!](\]\s*\|\s*{re.escape(task)}\s*\|)",
                              rf"\g<1>{mark}\g<2>", text, count=1, flags=re.M)
        if count != 1:
            raise SetupError(f"no row for {task} in STATE.md")
        marks = check_plan.ROW.findall(text)
        upcoming = next((name for state, name in marks if state in " ?!"), "DONE")
        text = re.sub(r"^(\*\*(?:TASK ถัดไป|NEXT TASK):\*\*)[^\n]*",
                      rf"\g<1> {upcoming}", text, count=1, flags=re.M)
        note = " ".join(note.split()).replace("|", "/")[:160]
        row = f"| {datetime.now():%Y-%m-%d %H:%M} | {task} | {result} | {note} |"
        write_atomic(self.state_path, (text.rstrip("\n") + "\n" + row + "\n").replace("\n", newline))
        self.reload()

    def rewind_range(self, rewind_to, src_task, note):
        """Reset every task in rewind_to..src_task back to [ ], move NEXT TASK, and log one row."""
        lo, hi = check_plan.order(rewind_to), check_plan.order(src_task)
        targets = [name for name, _ in self.rows if lo <= check_plan.order(name) <= hi]
        if rewind_to not in targets or src_task not in targets:
            raise SetupError(f"invalid rewind range {rewind_to}..{src_task}")
        raw = self.state_path.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in raw else "\n"
        text = raw.replace("\r\n", "\n")
        for name in targets:
            text, count = re.subn(rf"^(\|\s*\[)[ x~?!](\]\s*\|\s*{re.escape(name)}\s*\|)",
                                  rf"\g<1> \g<2>", text, count=1, flags=re.M)
            if count != 1:
                raise SetupError(f"no row for {name} in STATE.md")
        marks = check_plan.ROW.findall(text)
        upcoming = next((name for state, name in marks if state in " ?!"), "DONE")
        text = re.sub(r"^(\*\*(?:TASK ถัดไป|NEXT TASK):\*\*)[^\n]*",
                      rf"\g<1> {upcoming}", text, count=1, flags=re.M)
        note = " ".join(note.split()).replace("|", "/")[:160]
        row = f"| {datetime.now():%Y-%m-%d %H:%M} | {src_task}->{rewind_to} | ย้อนกลับไปซ่อม | {note} |"
        write_atomic(self.state_path, (text.rstrip("\n") + "\n" + row + "\n").replace("\n", newline))
        self.reload()
        return targets


def clean(text):
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    return [line.rstrip() for line in text.splitlines() if line.strip()]


# ---------- processes ----------

def kill_tree(process):
    """opencode.cmd starts child processes that keep the pipes open, so end them all."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       capture_output=True, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def short_model(model):
    """Return a short readable model name without provider prefix or tag."""
    return model.split("/")[-1].split(":")[0] if model else "model"


def summarize_event(line):
    """Turn one JSON event line from opencode into a short status string."""
    text = line.strip()
    if not text:
        return ""
    try:
        event = json.loads(text)
    except ValueError:
        return text[:80]
    if not isinstance(event, dict):
        return ""
    kind = event.get("type", "")
    part = event.get("part") if isinstance(event.get("part"), dict) else {}
    if kind == "tool_use" or part.get("type") == "tool":
        name = part.get("tool") or event.get("tool") or "tool"
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        detail = state.get("input", "")
        if isinstance(detail, dict):
            detail = detail.get("command") or detail.get("path") or detail.get("filePath") or ""
        return f"🔧 calling: {name} {str(detail)[:60]}".strip()
    content = part.get("text") or event.get("text") or ""
    if isinstance(content, str) and content.strip():
        one_line = " ".join(content.split())
        return f"💬 replying: {one_line[:75]}"
    return ""


def run_process(cmd, cwd, timeout, progress=None):
    """Return (exit code or None on timeout, stdout, stderr). `progress` gets (seconds, status)."""
    process = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=os.name != "nt")
    out_lines, err_lines = [], []
    last_status = [""]

    def drain(stream, target, track=False):
        for raw in iter(stream.readline, b""):
            text = raw.decode("utf-8", "replace")
            target.append(text)
            if track:
                summary = summarize_event(text)
                if summary:
                    last_status[0] = summary
        stream.close()

    t_out = threading.Thread(target=drain, args=(process.stdout, out_lines, True), daemon=True)
    t_err = threading.Thread(target=drain, args=(process.stderr, err_lines, False), daemon=True)
    t_out.start()
    t_err.start()
    try:
        start = time.monotonic()
        while True:
            left = timeout - (time.monotonic() - start)
            try:
                process.wait(timeout=min(left, PROGRESS_EVERY) if progress else left)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() - start >= timeout:
                    raise
                if progress:
                    progress(time.monotonic() - start, last_status[0])
        code = process.returncode
    except subprocess.TimeoutExpired:
        kill_tree(process)
        process.wait()
        code = None
    except BaseException:
        kill_tree(process)
        raise
    finally:
        t_out.join(timeout=2)
        t_err.join(timeout=2)
    return code, "".join(out_lines), "".join(err_lines)


def pick_model(config, override=None):
    model = override or config["model"]
    if not any(fnmatch.fnmatchcase(model, pattern) for pattern in config["allowed_models"]):
        raise SetupError(f"{model} is not in allowed_models {config['allowed_models']}")
    return model


def agent_hash(text):
    """install.py uses this too, to write agents.lock.json."""
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def verify_agent(name, cwd, home=None):
    """The agent file holds the model's permissions, so never run without the installed one."""
    home = home or CONFIG.parents[2]
    lock = load_json(home / "skills" / "llm-worker" / "agents.lock.json", {})
    path = home / "agents" / f"{name}.md"
    if name not in lock or not path.is_file():
        raise SetupError(f"agent {name} is not installed. Run install.py")
    if agent_hash(path.read_text(encoding="utf-8")) != lock[name]:
        raise SetupError(f"agent {name} was edited after install, so its permissions are unknown. Run install.py")
    # A project can override a global agent and give it more rights.
    cwd = Path(cwd).resolve()
    for folder in [home, *[place for root in (cwd, *cwd.parents) for place in (root, root / ".opencode")]]:
        if folder != home:
            for kind in ("agents", "agent"):
                if (folder / kind / f"{name}.md").is_file() and folder.name == ".opencode":
                    raise SetupError(f"{folder / kind / name}.md overrides the installed agent. Remove it")
        for config_name in ("opencode.json", "opencode.jsonc"):
            file = folder / config_name
            if file.is_file() and f'"{name}"' in file.read_text(encoding="utf-8", errors="replace"):
                raise SetupError(f"{file} changes agent {name}. Remove that entry")


def stop_session(exe, session):
    """Killing `opencode run` leaves the session working on the server, so stop it there too."""
    try:
        code, out, _ = run_process([exe, "api", "POST", f"/api/session/{session}/interrupt"],
                                   tempfile.gettempdir(), 30)
    except OSError:
        return False
    # A session that never started or already ended has nothing left to stop.
    return code == 0 or "NotFound" in out


def is_running(pid):
    if os.name == "nt":  # os.kill(pid, 0) would end the process on Windows
        run = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, check=False)
        return f'"{pid}"'.encode() in run.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def stop_orphans(exe, folder):
    """Stop sessions whose tool was closed or crashed. They would slow down every later run."""
    for path in folder.glob("ses_*.json"):
        pid = load_json(path, {}).get("pid")
        if isinstance(pid, int) and is_running(pid):
            continue
        if stop_session(exe, path.stem):
            print(f"stopped a leftover session: {path.stem}")
            path.unlink(missing_ok=True)


def time_limit(config, plan, task):
    info = check_plan.task_info(plan.tasks[task])
    estimate, limit = info["estimate"], config["time_limit"]
    if not estimate:
        return limit["default_sec"]
    # shortcut: fixed 90s/3x ceiling for prebuilt scripts; add config keys if a heavy app needs tuning.
    if info["style"] == "script":
        return max(90, 3 * estimate)
    return max(limit["min_sec"], limit["factor"] * estimate)


def session_key(plan, task):
    return check_plan.task_info(plan.tasks[task]).get("session")


def load_sessions(plan):
    return load_json(plan.meta / "sessions.json", {})


def save_session(plan, key, session_id, task, tokens_in):
    if not key or not session_id:
        return
    data = load_sessions(plan)
    prev = data.get(key) if isinstance(data.get(key), dict) else {}
    uses = prev.get("uses", 0) + 1 if prev.get("id") == session_id else 1
    data[key] = {"id": session_id, "last_task": task, "last_in": tokens_in, "uses": uses}
    save_json(plan.meta / "sessions.json", data)


def drop_session(plan, key):
    if not key:
        return
    data = load_sessions(plan)
    if key in data:
        del data[key]
        save_json(plan.meta / "sessions.json", data)


def log_usage(config, row):
    """Add one line per session to usage.jsonl: numbers only, so the real total can be counted, exams included."""
    path = ledger.shared_dir(config) / "usage.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row) + "\n")


def call_model(config, model, role, message, cwd, attachment=None, limit=None, label="", session_id=None,
               on_progress=None, workspace=None):
    """Run one session (fresh by default, or resume `session_id`). `message` must be a fixed string.

    The attachment is written into the .tmp folder of `workspace` (default: `cwd`) and deleted afterwards.
    """
    exe = shutil.which("opencode.cmd") or shutil.which("opencode")
    if not exe:
        raise SetupError("opencode is not on PATH")
    verify_agent(config["agents"][role], cwd)
    limit = limit or config["timeout_sec"][role]
    running = ledger.shared_dir(config) / "running"
    stop_orphans(exe, running)
    is_resume = bool(session_id)
    session = session_id or f"ses_llm{secrets.token_hex(11)}"
    marker = running / f"{session}.json"
    save_json(marker, {"pid": os.getpid()})
    finished = stopped = False

    mname = short_model(model)
    last_printed = [None, 0.0]

    def progress(seconds, status=""):
        eta_note = on_progress(seconds) if on_progress else ""
        tag = f"{label or role}  {seconds:3.0f}s/{limit}s" + (f" | {eta_note}" if eta_note else "")
        if not status:
            print(f"[{tag}] ⏳ waiting for {mname}...", flush=True)
            return
        if status == last_printed[0]:
            idle = seconds - last_printed[1]
            print(f"[{tag}] ⌛ still waiting on last step (+{idle:.0f}s)", flush=True)
            return
        last_printed[0], last_printed[1] = status, seconds
        print(f"[{tag}] {mname} {status}", flush=True)

    cmd = [exe, "run", "--session", session, "--model", model, "--agent", config["agents"][role], "--format", "json"]
    if not is_resume:
        cmd += ["--archived", "--title", f"local-llm {role}"]
    packet = None
    start = time.time()
    try:
        if attachment is not None:
            packet = tmp_dir(workspace or cwd, "packets") / f"packet-{secrets.token_hex(6)}.md"
            packet.write_text(attachment, encoding="utf-8", newline="\n")
            cmd += ["--file", str(packet)]
        start = time.time()
        code, out, err = run_process([*cmd, message], cwd, limit, progress)
        finished = code is not None
    finally:  # also after Ctrl+C
        stopped = finished or stop_session(exe, session)
        if stopped:
            marker.unlink(missing_ok=True)
        if packet is not None:
            try:
                packet.unlink(missing_ok=True)
            except OSError:
                pass  # still open in the stopped session. sweep_tmp removes it later
    text, tokens_in, tokens_out, errors, stamps = [], 0, 0, [], []
    usage = {"calls": 0, "fresh": 0, "write": 0, "read": 0, "out": 0}
    for line in out.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if isinstance(event.get("timestamp"), (int, float)):
            stamps.append(event["timestamp"])
        part = event.get("part") or {}
        if event.get("type") == "text":
            text.append(part.get("text", ""))
        elif event.get("type") == "step_finish":
            tokens = part.get("tokens") or {}
            cache = tokens.get("cache") or {}
            used = tokens.get("input", 0) + cache.get("read", 0)
            tokens_in = max(tokens_in, used)  # the fullest the context ever was
            tokens_out += tokens.get("output", 0)
            for key, value in (("calls", 1), ("fresh", tokens.get("input", 0)), ("write", cache.get("write", 0)),
                               ("read", cache.get("read", 0)), ("out", tokens.get("output", 0) + tokens.get("reasoning", 0))):
                usage[key] += value or 0
        elif event.get("type") == "error":
            errors.append(json.dumps(event.get("error", event), ensure_ascii=False)[:TAIL])
    if code is None:
        if stamps:
            stamps.append(time.time() * 1000)  # it was thinking until it was stopped
        errors.append(f"timeout after {limit}s" + ("" if stopped else ", session still running"))
    elif code:
        errors.append(f"exit {code}: {err.strip()[-TAIL:]}")
    elif not text and not errors:
        errors.append("empty reply")
    log_usage(config, {"at": ledger.stamp(start), "session": session, "role": role, "model": model, **usage,
                       "sec": round(time.time() - start, 1)})
    return {"text": "\n".join(text).strip(), "in": tokens_in, "out": tokens_out,
            "sec": time.time() - start,
            # Check-in is the first sign of an answer, check-out is the last. The start of the
            # program, the queue and the loading of the model stay outside.
            "work_sec": (max(stamps) - min(stamps)) / 1000 if stamps else 0.0, "error": "; ".join(errors),
            "timeout": code is None, "stopped": stopped, "session": session, "resumed": is_resume}


# ---------- exam ----------

def normal(value):
    """Compare meaning, not JSON style: 517 = "517" = "517 ", C:\\a = C:/a, True = "true"."""
    if isinstance(value, list):
        return [normal(item) for item in value]
    text = " ".join(str(value).split()).casefold()
    text = re.sub(r"\\+", "/", text)
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    return text


def unquoted_list(answer):
    """Return the list in '["B", "A"]', or the answer itself. Small models often put quotes around a list."""
    if not isinstance(answer, str) or not answer.strip().startswith("["):
        return answer
    try:
        return json.loads(answer)  # text that starts with [ can only be a list
    except (ValueError, RecursionError):
        return answer


def is_correct(question, answer):
    accepted = [question["answer"], *question.get("accept", [])]
    return any(normal(unquoted_list(answer) if isinstance(item, list) else answer) == normal(item) for item in accepted)


def parse_reply(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def parse_exam_reply(text, keys):
    """Read an exam reply, also when the model put extra braces between the answers.

    Small models write {"q1": {...}, {"q2": {...}}, "start_code": "..."}. Only braces are forgiven:
    any other damage, an unknown key or a repeated key still loses the whole reply.
    """
    answers = parse_reply(text)
    start, end = text.find("{"), text.rfind("}")
    if answers or start < 0 or end < start:
        return answers
    body, decoder = text[start:end + 1], json.JSONDecoder()
    found, position = {}, 0
    while not (found and STRAY_BRACES.fullmatch(body, position)):
        gap = (NEXT_ANSWER if found else STRAY_BRACES).match(body, position)
        if gap is None:
            return {}
        try:  # each round reads one key and its value, so position always moves forward
            key, position = decoder.raw_decode(body, gap.end())
            colon = COLON.match(body, position)
            if not isinstance(key, str) or key not in keys or key in found or colon is None:
                return {}
            found[key], position = decoder.raw_decode(body, colon.end())
        except ValueError:
            return {}
    return found


def load_exam(path, plan):
    path = Path(path).resolve()
    for folder in {plan.folder, plan.project().resolve()}:
        private = folder.joinpath(*guard.KIT_TMP, "private")
        if path.is_relative_to(folder) and not path.is_relative_to(private):
            raise SetupError(f"move the exam to {private}: the worker could read the answers here")
    data = load_json(path)
    questions = data.get("questions") if isinstance(data, dict) else None
    if not isinstance(questions, list) or not questions:
        raise SetupError('exam needs {"questions": [...]}')
    seen = set()
    for number, q in enumerate(questions, 1):
        if not isinstance(q, dict):
            raise SetupError(f"question {number}: must be an object")
        for key in ("id", "task", "type", "ask"):
            if not isinstance(q.get(key), str) or not q[key].strip():
                raise SetupError(f"question {number}: '{key}' must be text")
        if "answer" not in q:
            raise SetupError(f"{q['id']}: 'answer' is missing")
        if q["id"] in seen:
            raise SetupError(f"{q['id']}: used twice")
        seen.add(q["id"])
        if q["type"] not in TYPES:
            raise SetupError(f"{q['id']}: type must be one of {', '.join(TYPES)}")
        if q.get("bank", "main") not in ("main", "reserve"):
            raise SetupError(f"{q['id']}: bank must be main or reserve")
        if q["type"] == "missing" and q["answer"] != NOT_IN_PLAN:
            raise SetupError(f"{q['id']}: a 'missing' question must have the answer {NOT_IN_PLAN}")
        for key in ("choices", "accept"):
            if not isinstance(q.get(key, []), list):
                raise SetupError(f"{q['id']}: '{key}' must be a list")
        if q.get("choices") and normal(q["answer"]) not in [normal(c) for c in q["choices"]]:
            raise SetupError(f"{q['id']}: the answer is not one of the choices")
        plan.require(q["task"])
    return questions


def make_batches(questions, size, seed):
    """Shuffle, and keep questions with the same answer apart so one cannot leak the other."""
    common = {normal(value) for value in (NOT_IN_PLAN, True, False, "yes", "no")}
    shuffled = list(questions)
    random.Random(seed).shuffle(shuffled)
    batches = []
    for q in shuffled:
        key = json.dumps(normal(q["answer"]), ensure_ascii=False)
        for batch in batches:
            keys = {json.dumps(normal(o["answer"]), ensure_ascii=False) for o in batch}
            if len(batch) < size and (key.strip('"') in common or key not in keys):
                batch.append(q)
                break
        else:
            batches.append([q])
    return batches


def exam_sheet(packet, batch):
    """Codes at both ends reveal a context that was cut without an error."""
    first, last = secrets.token_hex(4), secrets.token_hex(4)
    asked = {f"q{n}": q for n, q in enumerate(batch, 1)}
    lines = [f"start code: {first}", "", "# PACKET", packet, "# QUESTIONS"]
    for key, q in asked.items():
        choices = f" Choose one of: {json.dumps(q['choices'], ensure_ascii=False)}" if q.get("choices") else ""
        lines.append(f"{key}: {q['ask']}{choices}")
    asked["start_code"] = {"id": "start code", "answer": first}
    asked["end_code"] = {"id": "end code", "answer": last}
    q_keys = [k for k in asked if k not in ("start_code", "end_code")]
    lines += ["", f"Reply with one JSON object with the keys: {', '.join(asked)}",
              f"For {', '.join(q_keys)} use {{\"answer\": <value>, \"why\": \"<short reason citing the packet>\"}}. "
              "For start_code and end_code use the plain string.",
              "", f"end code: {last}"]
    return "\n".join(lines) + "\n", asked


def exam_gap(question, got):
    """Classify a wrong exam answer so the manager knows whether to enrich the plan or fix reasoning."""
    if normal(got) == normal(NOT_IN_PLAN) and normal(question["answer"]) != normal(NOT_IN_PLAN):
        return "missing_in_plan"
    if normal(question["answer"]) == normal(NOT_IN_PLAN):
        return "guessed_when_missing"
    return "wrong_logic"


def ask_batch(config, model, packet, batch, workspace):
    """Return (reply, asked, answers, largest input tokens, times asked again).

    A reply with neither code gives no proof that the model saw the file, so the batch is asked again in
    a fresh session with new codes. One code alone means the context was cut: that is a real failure.
    Whether the answers are right plays no part in this decision.
    """
    largest = again = 0
    while True:
        sheet, asked = exam_sheet(packet, batch)
        # Running in a neutral folder keeps AGENTS.md of the project out of the exam. Nothing is written there.
        reply = call_model(config, model, "exam",
                           "Answer the questions in the attached file. JSON only.",
                           tempfile.gettempdir(), sheet, workspace=workspace)
        largest = max(largest, reply["in"])
        text = reply["text"].casefold()
        saw_file = any(asked[key]["answer"] in text for key in ("start_code", "end_code"))
        if saw_file or reply["error"] or again >= EXAM_REASKS:
            return reply, asked, parse_exam_reply(reply["text"], asked), largest, again
        again += 1


def run_exam(config, model, plan, questions, repeat, omit=None, quiet=False):
    """Return (all passed, largest input tokens, failed question ids)."""
    limit = config["budget"]["baseline_max_tokens"] + config["budget"]["packet_max_tokens"]
    by_task = {}
    for q in questions:
        by_task.setdefault(q["task"], []).append(q)
    right = total = biggest = asked_again = 0
    failed = []
    gaps = {}
    for turn in range(repeat):
        for task, group in by_task.items():
            packet = plan.packet(task, omit)
            for batch in make_batches(group, config["exam"]["questions_per_call"], f"{task}-{turn}"):
                reply, asked, answers, used, again = ask_batch(config, model, packet, batch, plan.project())
                asked_again += again
                wrong = []
                pass_whys = []
                for key, q in asked.items():
                    raw = answers.get(key)
                    if isinstance(raw, dict) and "answer" in raw:
                        val, why = raw["answer"], raw.get("why", "")
                    else:
                        val, why = raw, ""
                    if key not in answers or not is_correct(q, val):
                        wrong.append((q, val, why))
                    elif q.get("type") == "cause_effect" and why:
                        pass_whys.append((q["id"], why))
                over = used > limit
                biggest = max(biggest, used)
                total += len(asked)
                right += len(asked) - len(wrong)
                failed += [q["id"] for q, _, _ in wrong] + (["token budget"] if over else [])
                if quiet:
                    continue
                verdict = "FAIL" if wrong or over else "PASS"
                print(f"{verdict} {task} round {turn + 1}: {len(asked) - len(wrong)}/{len(asked)}"
                      f"  in {reply['in']}  out {reply['out']}  {reply['sec']:.0f}s", flush=True)
                if again:
                    print(f"  asked again {again}x: the reply before this one had neither code")
                if reply["error"]:
                    print(f"  error: {reply['error']}")
                if over:
                    print(f"  over budget: {used} > {limit} tokens")
                for q, got, why in wrong:
                    gap = exam_gap(q, got)
                    gaps[gap] = gaps.get(gap, 0) + 1
                    note = f"  (why: {why})" if why else ""
                    print(f"  [{gap}] {q['id']}: want {q['answer']!r}, got {got!r}{note}")
                for qid, why in pass_whys:
                    print(f"  [why] {qid}: {why}")
    percent = 100 * right / total if total else 0
    passed = percent >= config["exam"]["pass_percent"] and "token budget" not in failed
    if not quiet:
        print(f"{'PASS' if passed else 'FAIL'} {right}/{total} = {percent:.1f}%"
              f"  largest input {biggest} tokens  model {model}")
        if asked_again:
            print(f"  asked again: {asked_again} (no proof that the file was read)")
        if gaps:
            summary = ", ".join(f"{k}={v}" for k, v in sorted(gaps.items()))
            print(f"  diagnosis: {summary}")
    return passed, biggest, sorted(set(failed))


# ---------- checking work ----------

def matches(expected, output):
    lines = [" ".join(line.split()) for line in output.splitlines() if line.strip()]
    if not lines:
        return False
    if expected.startswith("re:"):
        return re.search(expected[3:], output.replace("\r\n", "\n"), re.M) is not None
    span = check_plan.RANGE.fullmatch(expected)
    if span:
        try:
            return float(span.group(1)) <= float(lines[-1].replace(",", "")) <= float(span.group(2))
        except ValueError:
            return False
    return " ".join(expected.split()) in lines


def shell_command(command, root):
    """Run multi-line check/preflight commands fail-fast on both Windows PowerShell and POSIX sh."""
    if os.name != "nt":
        return ["sh", "-e", "-c", command]
    # The command is written as plain text, so that people and virus scanners can read what is going to run.
    path = tmp_dir(root, "checks") / f"{hashlib.sha256(command.encode('utf-8')).hexdigest()[:16]}.ps1"
    path.write_text(command, encoding="utf-8-sig")          # Windows PowerShell 5.1 needs the mark to read Thai
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "RemoteSigned",
            "-File", str(Path(__file__).resolve().parent / "run_check.ps1"), str(path)]


def run_check(config, plan, task, cwd=None):
    """Run the task's own check command and describe the outcome."""
    command, expected = check_plan.check_spec(plan.tasks[task])
    if not command or not expected:
        raise SetupError(f"{task}: no readable check command and expected value")
    start, root = time.time(), cwd or plan.project()
    code, out, err = run_process(shell_command(command, root), root, config["timeout_sec"]["check"])
    passed = code == 0 and matches(expected, out)
    status = "timeout" if code is None else f"exit {code}"
    output = f"stdout:\n{out.strip()[-TAIL:]}\nstderr:\n{err.strip()[-TAIL:]}"
    return {"passed": passed, "sec": time.time() - start, "output": output,
            "error_type": "" if passed else error_type(code, out + "\n" + err),
            "error_id": "" if passed else error_id(output),
            "report": f"check command:\n{command.strip()}\nexpected: {expected}\n{status}\n{output}"}


def error_type(code, output):
    if code is None:
        return "timeout"
    names = re.findall(r"^\s*(?:\w+\.)*(\w+(?:Error|Exception))\b", output, re.M)
    return names[-1] if names else "wrong_value" if code == 0 else "exit_code"


def error_id(output):
    """The same mistake gets the same id, even when line numbers differ."""
    return hashlib.sha256(re.sub(r"\d+", "#", output).encode("utf-8")).hexdigest()[:10]


def plan_files(plan):
    names = ("STATE.md", "CONTEXT.md", "BLOCKED.md", "playbook.json", "steps", ".local_llm")
    return [*(plan.folder / name for name in names), plan.folder.joinpath(*guard.KIT_TMP)]


def take_snapshot(config, plan, task, root=None):
    """None when the task does not say which files it may change."""
    if not check_plan.task_info(plan.tasks[task])["allow"]:
        return None
    return guard.snapshot(root or plan.project(), config["ignore_dirs"], plan_files(plan))


def file_changes(config, plan, task, before, root=None):
    if before is None:
        return [], [], None
    after = take_snapshot(config, plan, task, root)
    changed, extra = guard.compare(before, after, check_plan.task_info(plan.tasks[task])["allow"])
    return changed, extra, after


def deliverable_updates(before, after, patterns):
    """Return declared non-helper deliverable paths created or modified since `before`."""
    if before is None or after is None or not patterns:
        return []
    return sorted(path for path, info in after.items()
                  if before.get(path) != info and guard.allowed(path, patterns))


def quarantine_files(plan, tag, rel_paths, root=None):
    """Move unapproved new files out of the workspace into .local_llm/quarantine/<tag>/ safely."""
    if not rel_paths:
        return None
    base = (root or plan.project()).resolve()
    dest_root = plan.meta / "quarantine" / tag
    moved = []
    for rel in rel_paths:
        src = (base / rel).resolve()
        if not src.is_relative_to(base) or not src.is_file():
            continue
        dest = dest_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(src), str(dest))
        except OSError:
            continue
        moved.append(rel)
        parent = src.parent
        while parent != base and parent.is_relative_to(base):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return dest_root if moved else None


# ---------- attempts ----------

def new_run(config, plan, task, mode, model):
    return {"id": secrets.token_hex(4), "mode": mode, "model": model, "start": time.time(),
            "model_sec": 0.0, "work_sec": 0.0, "in": 0, "out": 0, "said": "", "timing_ok": True,
            "before": take_snapshot(config, plan, task)}


def add_reply(run, reply):
    run["model_sec"] += reply["sec"]
    run["work_sec"] += reply["work_sec"]
    run["in"] = max(run["in"], reply["in"])
    run["out"] += reply["out"]
    run["said"] = reply["text"][-400:] or run["said"]


def attempt_state(plan, task):
    state = load_json(plan.meta / "attempts.json", {}).get(task, {})
    if isinstance(state, int):  # written by the first version of this tool
        state = {"count": state}
    return {"count": 0, "error_id": "", "stage": "plan", "guide": "", **state}


def set_attempt_state(plan, task, state):
    path = plan.meta / "attempts.json"
    data = load_json(path, {})
    data.pop(task, None)
    if state:
        data[task] = state
    save_json(path, data)


# ---------- manager prep & probe KB ----------

def format_model_obj(obj, allow_id=True):
    if isinstance(obj, str):
        text = obj.strip()
        return text if "/" in text else ""
    if not isinstance(obj, dict):
        return ""
    provider = str(obj.get("providerID") or obj.get("provider") or "").strip()
    model_id = str((obj.get("id") if allow_id else "") or obj.get("modelID") or "").strip()
    variant = str(obj.get("variant") or "").strip()
    if not model_id:
        return ""
    full = f"{provider}/{model_id}" if provider and "/" not in model_id else model_id
    return f"{full}#{variant}" if variant and "#" not in full else full


def parse_session_export(data, started_at=None):
    """Extract manager model, human idle wait gaps, and manager tokens from OpenCode session JSON."""
    if not isinstance(data, dict):
        return {"model": "", "human_wait_sec": 0.0, "in": 0, "out": 0}
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    detected = ""
    for raw in reversed(messages):
        msg = raw.get("info") if isinstance(raw, dict) and isinstance(raw.get("info"), dict) else raw
        if not isinstance(msg, dict):
            continue
        mtype = str(msg.get("type") or msg.get("role") or "")
        if mtype and mtype not in ("assistant", "model-switched"):
            continue
        detected = format_model_obj(msg.get("model"), allow_id=True) or format_model_obj(msg, allow_id=False)
        if detected:
            break
    if not detected:
        detected = format_model_obj(info.get("model"), allow_id=True) or format_model_obj(info, allow_id=False)

    started_ms = int(float(started_at or 0) * 1000)
    last_active_ms = None
    human_wait_sec = 0.0
    in_peak = 0
    out_total = 0
    for raw in messages:
        msg = raw.get("info") if isinstance(raw, dict) and isinstance(raw.get("info"), dict) else raw
        if not isinstance(msg, dict):
            continue
        mtype = str(msg.get("type") or msg.get("role") or "")
        mtime = msg.get("time") if isinstance(msg.get("time"), dict) else {}
        created = mtime.get("created")
        ended = mtime.get("completed") or mtime.get("streamed") or created
        if mtype == "assistant":
            if isinstance(ended, (int, float)) and ended >= started_ms:
                last_active_ms = ended if last_active_ms is None else max(last_active_ms, ended)
            if isinstance(created, (int, float)) and created >= max(0, started_ms - 1000):
                tok = msg.get("tokens") if isinstance(msg.get("tokens"), dict) else {}
                cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
                # Text that is written to the cache was read by the model as well.
                used_in = sum(int(value or 0) for value in (tok.get("input"), cache.get("read"), cache.get("write")))
                used_out = int(tok.get("output") or 0) + int(tok.get("reasoning") or 0)
                in_peak = max(in_peak, used_in)
                out_total += used_out
        elif mtype == "idle":
            if isinstance(ended, (int, float)) and ended >= started_ms:
                last_active_ms = ended if last_active_ms is None else max(last_active_ms, ended)
        elif mtype == "user":
            if isinstance(created, (int, float)) and created >= started_ms:
                if last_active_ms is not None and created > last_active_ms:
                    human_wait_sec += (created - last_active_ms) / 1000.0
                last_active_ms = None
    return {"model": detected, "human_wait_sec": round(human_wait_sec, 1), "in": in_peak, "out": out_total}


def inspect_manager_session(config, override=None, started_at=None):
    explicit = str(override or os.environ.get("LOCAL_LLM_MANAGER_MODEL") or config.get("manager_model") or "").strip()
    sid = os.environ.get("OPENCODE_SESSION_ID", "").strip()
    fallback = {"model": explicit or "unknown", "session": sid, "human_wait_sec": 0.0, "in": 0, "out": 0}
    if not sid or not config.get("manager_session_export", True):
        return fallback
    exe = shutil.which("opencode.cmd") or shutil.which("opencode")
    if not exe:
        return fallback
    try:
        proc = subprocess.run([exe, "session", "export", "--sanitize", sid],
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
        if proc.returncode != 0 or not proc.stdout:
            return fallback
        parsed = parse_session_export(json.loads(proc.stdout.decode("utf-8", "replace")), started_at=started_at)
        return {**parsed, "model": explicit or parsed["model"] or "unknown", "session": sid}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return fallback


def active_prep_file(config):
    sid = re.sub(r"[^A-Za-z0-9_-]", "_", os.environ.get("OPENCODE_SESSION_ID", "").strip()) or "default"
    return ledger.shared_dir(config) / "active_prep" / f"{sid}.json"


def fresh_prep(stage="initial", start=None, manager_model=""):
    return {"run": secrets.token_hex(4), "stage": stage, "start": time.time() if start is None else float(start),
            "probe_sec": 0.0, "verify_sec": 0.0, "exam_rounds": 0, "probes_reused": 0, "probes_recorded": 0,
            "manager_model": str(manager_model or "")}


def prep_meta_folder(plan_or_folder):
    if plan_or_folder is None:
        return None, None
    if isinstance(plan_or_folder, Plan):
        return plan_or_folder.folder, plan_or_folder.meta
    root = Path(plan_or_folder).resolve()
    return root, root / ".local_llm"


def start_prep(config, plan=None, stage="initial", manager_model=""):
    state = fresh_prep(stage=stage, manager_model=manager_model)
    save_json(active_prep_file(config), state)
    _, meta = prep_meta_folder(plan)
    if meta is not None:
        save_json(meta / "prep.json", state)
    return state


def ensure_active_prep(config):
    path = active_prep_file(config)
    data = load_json(path, {})
    if not data.get("run") or time.time() - float(data.get("start", 0)) > PREP_STALE_SEC:
        data = fresh_prep()
        save_json(path, data)
    return data


def inferred_plan_start(folder):
    now = time.time()
    root = Path(folder)
    candidates = [root / "STATE.md", root / "CONTEXT.md", *sorted((root / "steps").glob("P*.md"))]
    stamps = []
    for path in candidates:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if now - PREP_FILE_WINDOW_SEC <= mtime <= now:
            stamps.append(mtime)
    return min(stamps) if stamps else now


def claim_plan_prep(config, plan_or_folder):
    root, meta = prep_meta_folder(plan_or_folder)
    pfile = meta / "prep.json"
    now = time.time()
    data = load_json(pfile, {})
    if data.get("run") and now - float(data.get("start", 0)) <= PREP_STALE_SEC:
        return data
    ap = active_prep_file(config)
    adata = load_json(ap, {})
    if adata.get("run") and now - float(adata.get("start", 0)) <= PREP_STALE_SEC:
        save_json(pfile, adata)
        return adata
    stage = "repair" if (meta / "plan.lock.json").is_file() else "initial"
    state = fresh_prep(stage=stage, start=inferred_plan_start(root))
    save_json(pfile, state)
    return state


def update_prep(config, plan=None, **deltas):
    _, meta = prep_meta_folder(plan)
    if meta is not None:
        state = claim_plan_prep(config, plan)
        target = meta / "prep.json"
    else:
        state = ensure_active_prep(config)
        target = active_prep_file(config)
    for key, val in deltas.items():
        if key in ("probe_sec", "verify_sec"):
            state[key] = round(float(state.get(key, 0.0)) + max(0.0, float(val)), 2)
        elif key in ("exam_rounds", "probes_reused", "probes_recorded"):
            state[key] = int(state.get(key, 0)) + int(val)
    save_json(target, state)
    if meta is not None and active_prep_file(config).is_file():
        ap = load_json(active_prep_file(config), {})
        if ap.get("run") == state.get("run"):
            save_json(active_prep_file(config), state)
    return state


def finish_plan_prep(config, plan, task_count, worker_model=None, override_model=None):
    prep = claim_plan_prep(config, plan)
    prev_lock = load_json(plan.meta / "plan.lock.json", {})
    seal_count = int(prev_lock.get("seal_count", 1 if prev_lock else 0)) + 1
    stage = "repair" if seal_count > 1 or prep.get("stage") == "repair" else "initial"
    now = time.time()
    start = min(float(prep.get("start", now)), now)
    info = inspect_manager_session(config, override=override_model or prep.get("manager_model"), started_at=start)
    mgr_model = info["model"]
    wall_sec = max(0.0, now - start)
    wait_sec = min(wall_sec, max(0.0, float(info.get("human_wait_sec", 0.0))))
    work_sec = max(0.0, wall_sec - wait_sec)
    entry = {
        "v": 3,
        "plan": ledger.plan_id(plan.folder),
        "run": prep["run"],
        "task": "PLAN",
        "kind": "plan",
        "style": "-",
        "model": worker_model or prev_lock.get("model") or config.get("model", ""),
        "manager_model": mgr_model,
        "mode": "plan_prep",
        "attempt": seal_count,
        "stage": stage,
        "start": ledger.stamp(start),
        "end": ledger.stamp(now),
        "sec": round(wall_sec, 1),
        "work_sec": round(work_sec, 1),
        "wait_sec": round(wait_sec, 1),
        "probe_sec": round(float(prep.get("probe_sec", 0.0)), 1),
        "verify_sec": round(float(prep.get("verify_sec", 0.0)), 1),
        "task_count": int(task_count),
        "probes_reused": int(prep.get("probes_reused", 0)),
        "probes_recorded": int(prep.get("probes_recorded", 0)),
        "exam_rounds": int(prep.get("exam_rounds", 0)),
        "in": int(info.get("in", 0)),
        "out": int(info.get("out", 0)),
        "result": "sealed",
        "timing_ok": True,
    }
    ledger.append(config, plan.meta, entry)
    (plan.meta / "prep.json").unlink(missing_ok=True)
    ap = active_prep_file(config)
    if ap.is_file() and load_json(ap, {}).get("run") == prep.get("run"):
        ap.unlink(missing_ok=True)
    return mgr_model, seal_count, entry


def chosen_values(plan, info):
    """{parameter file: {NAME: value}} as the model left it. A file that cannot be read is left out."""
    out = {}
    for name in check_plan.param_files(info) if info["style"] == "params" else ():
        try:
            found = check_plan.read_params((plan.project() / name).read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError, ValueError):
            continue  # the check of the task reports it, the ledger only remembers
        # Anything that JSON cannot hold is kept as text, so an odd value never stops the work.
        out[name] = {key: item["value"] if item["constant"] and isinstance(item["value"], (bool, int, float, str, type(None)))
                     else repr(item["value"])[:200] if item["constant"] else "(not a plain value)"
                     for key, item in found.items()}
    return out


def log_attempt(config, plan, task, run, number, stage, result, check, **more):
    info, end = check_plan.task_info(plan.tasks[task]), time.time()
    mgr_model = load_json(plan.meta / "plan.lock.json", {}).get("manager_model", "")
    # An interactive runner checks in with `next` and out with `done`.
    work = end - run["start"] if run["mode"] == "runner" else run["work_sec"]
    entry = {"v": 3, "plan": ledger.plan_id(plan.folder), "run": run["id"], "task": task,
             "kind": info["kind"], "style": info["style"], "model": run["model"],
             "manager_model": mgr_model, "mode": run["mode"],
             "attempt": number, "stage": stage, "start": ledger.stamp(run["start"]),
             "end": ledger.stamp(end), "sec": round(end - run["start"], 1),
             "work_sec": round(work, 1), "wait_sec": round(max(0.0, run["model_sec"] - work), 1),
             "model_sec": round(run["model_sec"], 1), "check_sec": round(check.get("sec", 0), 1),
             "in": run["in"], "out": run["out"], "result": result,
             "error_type": check.get("error_type", ""), "error_id": check.get("error_id", ""),
             "estimate": info["estimate"], "timing_ok": run["timing_ok"],
             "level": (plan.level() or {}).get("level", ""),
             "error": "" if result == "pass" else check.get("output", "")[-TAIL:],
             "said": run["said"], **more}
    values = chosen_values(plan, info) if run["mode"] != "bench" else {}  # bench works in a copy
    if values:  # only in the plan: `ledger.PUBLIC` keeps both out of the shared ledger
        entry.update(values=values, measured=check.get("output", "")[-TAIL:])
    ledger.append(config, plan.meta, entry)


def matching_fixes(plan, task, output):
    book = load_json(plan.folder / "playbook.json", {})
    entry = book.get("tasks", {}).get(task, {})
    return [fix for fix in [*entry.get("fixes", []), *book.get("common", [])]
            if re.search(fix["when"], output, re.I | re.M)][:2]


def guidance(config, plan, task, output, count, repeated):
    """Choose the help for the next attempt. Return (stage, text)."""
    book = load_json(plan.folder / "playbook.json", {})
    entry = book.get("tasks", {}).get(task, {})
    fixes = matching_fixes(plan, task, output)
    last = count + 1 >= config["max_attempts"]
    hints = check_plan.task_hints(book, task)
    known = bool(fixes) and not repeated
    # Hints come before the fallback, because the fallback takes the decision away from the model.
    give_up = count > len(hints) and not known if hints else repeated or last
    if hints and not known and not (give_up and entry.get("fallback")):
        # One more hint after every failed attempt. The earlier ones stay, because the session is new.
        shown = hints[:count]
        lines = [f"- Hint {number}: {hint}" for number, hint in enumerate(shown, 1)]
        return f"hint{len(shown)}", ("You are still the one who decides. These hints show where to look, not the answer:\n"
                                     + "\n".join(lines) + "\nMeasure it in the real files, say in one sentence what you "
                                     "learned, then change one thing and run the check.")
    if entry.get("fallback") and give_up:
        return "fallback", ("Stop the first method. This replaces the numbered steps above, the allowed files and the check "
                            f"stay the same:\n{entry['fallback']}")
    if known:
        lines = [f"- Look at: {fix['check']}\n  Fix: {fix['fix']}" for fix in fixes]
        return "playbook", "Known problem. Fix only this, even if the steps above say otherwise:\n" + "\n".join(lines)
    allow = check_plan.task_info(plan.tasks[task])["allow"]
    limit = f"\nChange only: {', '.join(allow)}" if allow else ""
    return "self", ("No prepared fix matches. Solve it yourself:\n1. Read the error above.\n"
                    "2. Open only the file that causes it.\n3. State the cause in one sentence.\n"
                    "4. Make one small fix that is different from the last attempt.\n"
                    "5. Run the check. In the report, say what the cause and the fix were." + limit)


def coach_note(plan, task):
    """Tell the planner how to help without taking the decision away. Empty for tasks without decisions."""
    book = load_json(plan.folder / "playbook.json", {})
    if check_plan.task_info(plan.tasks[task])["style"] not in ("params", "solve") and not check_plan.task_hints(book, task):
        return ""
    name = task.lower().replace(".", "_")
    if not load_json(plan.meta / "repairs.json", {}).get(task, 0):
        return (f"\nCoach, first repair: do not give the answer. Write tools/hints/{name}_hint.py that measures the real "
                "data and prints what matters (counts, differences, smallest and largest value). Tell the task to run "
                "it, and make the hints in playbook.json narrower.\n")
    return (f"\nCoach, second repair: show how it is done on other data. Add a finished example in "
            f"tools/hints/{name}_example.py with its own small input, explain why it works, and let the model do the "
            "real one itself.\n")


def param_problems(plan, task):
    """Values that the model chose outside the limits sealed with the plan."""
    out = []
    for name, limits in load_json(plan.meta / "plan.lock.json", {}).get("params", {}).get(task, {}).items():
        try:
            source = (plan.project() / name).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            out.append(f"{name}: {exc}")
            continue
        out += [f"{name}: {item}" for item in check_plan.params_outside(source, limits)]
    return out


def preflight(config, plan, task):
    """Check the plan's assumptions with a command before any model time is spent."""
    found = check_plan.PREFLIGHT.search(plan.tasks[task])
    if not found:
        return
    command = found.group(1).strip()
    code, out, err = run_process(shell_command(command, plan.project()), plan.project(), config["timeout_sec"]["check"])
    if code == 0:
        return
    report = f"{command}\nexit {code}\n{out.strip()[-TAIL:]}\n{err.strip()[-TAIL:]}"
    write_atomic(plan.folder / "BLOCKED.md",
                 f"# BLOCKED {task}\n\nThe preflight failed, so the plan does not match the real data. "
                 f"The model was not called.\n\n````text\n{report}\n````\n\n"
                 f"Planner: fix {task}, run stress --final, seal, then unblock {task}.\n")
    start_prep(config, plan, stage="repair")
    plan.record(task, "!", "ติดปัญหา", "เช็กก่อนไม่ผ่าน ดู BLOCKED.md")
    raise Blocked(f"{task}: preflight failed. See BLOCKED.md\n{report}")


def settle(config, plan, task, run):
    """Judge one attempt, log it, and record progress. Return (passed, text for the model)."""
    tries = attempt_state(plan, task)
    number = tries["count"] + 1
    info = check_plan.task_info(plan.tasks[task])
    kind = info["kind"]
    changed, extra, after = file_changes(config, plan, task, run["before"])
    if extra:
        qdir = quarantine_files(plan, f"{task}-{run['id']}-a{number}", extra)
        if after is not None:
            for rel in extra:
                after.pop(rel, None)
        where = f" -> .local_llm/quarantine/{qdir.name}" if qdir else ""
        print(f"WARN {task}: quarantined unapproved new files{where}: {', '.join(extra[:10])}", flush=True)
    if changed:
        text = "changed or deleted files that this task may not touch:\n" + "\n".join(changed[:20])
        check = {"passed": False, "output": text, "report": text, "error_type": "forbidden_change"}
    elif outside := param_problems(plan, task):
        text = "the parameter file is not ready, so the check did not run:\n" + "\n".join(outside[:20])
        check = {"passed": False, "output": text, "report": text, "error_type": "param_range", "error_id": error_id(text)}
    else:
        check = run_check(config, plan, task)
        if run.get("timeout") and not check["passed"]:
            check["error_type"] = "timeout"
            check["report"] += "\nThe attempt ran out of time. Do not think for long. Do the steps directly."
        elif check["passed"] and kind != "setup" and after is not None:
            deliverables = check_plan.deliverable_patterns(info)
            if deliverables and not deliverable_updates(run["before"], after, deliverables):
                msg = ("no deliverable in May change was created or updated during this task "
                       f"(stale pre-existing output is not accepted): {', '.join(deliverables)}")
                check = {"passed": False, "sec": check["sec"], "output": msg,
                         "error_type": "stale_output", "error_id": error_id(msg),
                         "report": f"{check['report']}\n{msg}"}
    skey = session_key(plan, task)
    if check["passed"]:
        log_attempt(config, plan, task, run, number, tries["stage"], "pass", check)
        set_attempt_state(plan, task, None)
        if skey:
            if run.get("in_peak", 0) > config["budget"]["work_warn_tokens"]:
                drop_session(plan, skey)
                print(f"INFO {task}: reset session '{skey}' (context {run['in_peak']} > {config['budget']['work_warn_tokens']})", flush=True)
            else:
                save_session(plan, skey, run.get("session"), task, run.get("in_peak", 0))
        expected = check_plan.check_spec(plan.tasks[task])[1]
        if kind == "creative":
            plan.record(task, "~", "ผ่านตัวเลข รอคนดู", expected)
        else:
            plan.record(task, "x", "ผ่าน", expected)
        return True, check["report"]
    # Failed/timed-out attempts never keep the session, so retries start clean.
    drop_session(plan, skey)
    rewind_to = info.get("rewind") if not changed else None
    rpath = plan.meta / "rewinds.json"
    rewinds = load_json(rpath, {}) if rewind_to else {}
    can_rewind = bool(rewind_to) and rewinds.get(task, 0) < config.get("max_rewinds", 1)
    immediate_qc_rewind = (
        can_rewind
        and kind == "check"
        and check.get("error_type") not in ("SyntaxError", "IndentationError")
        and not matching_fixes(plan, task, check["output"] + "\n" + run["said"])
    )
    blocked = bool(changed) or number >= config["max_attempts"]
    if can_rewind and (immediate_qc_rewind or (blocked and not changed)):
        log_attempt(config, plan, task, run, number, tries["stage"], "rewind", check)
        save_json(rpath, {**rewinds, task: rewinds.get(task, 0) + 1})
        guide = (f"## Rewound from {task}\n{check['report']}\n\n"
                 f"Fix the root cause in {rewind_to} (and downstream tasks) so {task} can pass on re-check.\n")
        targets = plan.rewind_range(rewind_to, task, f"จาก {task}: ดูผลตรวจ")
        for name in targets:
            set_attempt_state(plan, name, None)
            drop_session(plan, session_key(plan, name))
        set_attempt_state(plan, rewind_to, {"count": 0, "error_id": "", "stage": "rewind", "guide": guide})
        print(f"↩️ REWIND {task} -> {rewind_to} (reset {', '.join(targets)})", flush=True)
        return False, f"REWIND:{rewind_to}"
    result = "violation" if changed else "blocked" if blocked else "fail"
    log_attempt(config, plan, task, run, number, tries["stage"], result, check)
    if blocked:
        set_attempt_state(plan, task, {**tries, "count": number, "violation": bool(changed)})
        rows = [row for row in ledger.read(plan.meta) if row["run"] == run["id"]]
        history = "\n".join(f"- attempt {row['attempt']} ({row['stage']}): {row['result']} "
                            f"{row['error_type']}, {row['sec']:.0f}s" for row in rows)
        write_atomic(plan.folder / "BLOCKED.md",
                     f"# BLOCKED {task}\n\n{history}\n\n````text\n{check['report']}\n````\n\n"
                     f"Model says (not verified): {run['said'] or '-'}\n\n"
                     f"Planner: fix only {task}, run stress --final, seal, then unblock {task}.\n"
                     + ("" if changed else coach_note(plan, task)))
        start_prep(config, plan, stage="repair")
        plan.record(task, "!", "ติดปัญหา", "ดู BLOCKED.md")
        raise Blocked(f"{task} stopped after attempt {number}. See BLOCKED.md\n{check['report']}")
    # A method that ran out of time is not worth repeating.
    repeated = bool(run.get("timeout")) or check["error_id"] == tries["error_id"]
    stage, advice = guidance(config, plan, task, check["output"] + "\n" + run["said"], number, repeated)
    guide = f"## The previous attempt failed\n{check['report']}\n\n## What to do now\n{advice}\n"
    set_attempt_state(plan, task, {"count": number, "error_id": check["error_id"],
                                   "stage": stage, "guide": guide})
    return False, guide


# ---------- creative ----------

def load_direction(plan, task):
    """None for a normal task."""
    if check_plan.task_info(plan.tasks[task])["kind"] != "creative":
        return None
    data = load_json(plan.folder / "steps" / f"{task}.creative.json")
    errors = creative.problems(data)
    if errors:
        raise SetupError(f"{task}.creative.json: {'; '.join(errors)}")
    return data


def pick_idea(config, model, plan, task, run=None, fresh=False):
    """Ask for ideas once, let code choose one, and keep it for every retry."""
    data = load_direction(plan, task)
    if data is None:
        return ""
    key = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
    path = plan.meta / "ideas.json"
    saved = load_json(path, {})
    note = load_json(plan.meta / "review.json", {}).get(task, "")
    if fresh or saved.get(task, {}).get("direction") != key:
        reply = call_model(config, model, "idea", "Follow the brief in the attached file. JSON only.",
                           tempfile.gettempdir(), creative.idea_sheet(data, config["ideas"], note),
                           workspace=plan.project())
        if run:
            add_reply(run, reply)
        idea, notes = creative.choose(data, parse_reply(reply["text"]))
        saved[task] = {"direction": key, "idea": idea, "reply": reply["text"][:4000]}
        save_json(path, saved)
        for line in notes:
            print(f"  idea {line}")
        print(f"{task} idea: {idea['idea']}  in {reply['in']}  out {reply['out']}  {reply['sec']:.0f}s"
              f"  {reply['error']}", flush=True)
    text = "\n" + creative.brief_for_work(data, saved[task]["idea"])
    return text + (f"\n## The user asked for this change\n{note}\n" if note else "")


# ---------- commands ----------

def cmd_ping(config, args):
    model = pick_model(config, args.model)
    reply = call_model(config, model, "exam", PING, tempfile.gettempdir())
    limit = config["budget"]["baseline_max_tokens"]
    ok = not reply["error"] and "READY" in reply["text"] and reply["in"] <= limit
    print(f"{'PASS' if ok else 'FAIL'} {model}  baseline {reply['in']} tokens (limit {limit})"
          f"  {reply['sec']:.0f}s  reply {reply['text'][:80]!r} {reply['error']}")
    return 0 if ok else 1


def cmd_doctor(config, args):
    """Check the whole installation. Changes nothing except one test session."""
    exe = shutil.which("opencode.cmd") or shutil.which("opencode")

    def opencode(*words):
        if not exe:
            raise SetupError("not on PATH")
        code, out, err = run_process([exe, *words], tempfile.gettempdir(), 60)
        if code != 0:
            raise SetupError((err or out).strip()[-200:] or "timeout")
        return out.strip()

    def agents():
        for name in [*config["agents"].values(), "local-runner"]:
            verify_agent(name, Path.cwd())
        return "installed and unchanged"

    def model():
        name = pick_model(config, args.model)
        if name.split("#")[0] not in opencode("models").split():
            raise SetupError(f"{name} is not in 'opencode models'. Check the provider in opencode.jsonc")
        return name

    def folder():
        path = ledger.shared_dir(config)
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            return str(path)

    def answer():
        name = pick_model(config, args.model)
        reply = call_model(config, name, "exam", PING, tempfile.gettempdir())
        if reply["error"] or "READY" not in reply["text"]:
            raise SetupError(reply["error"] or f"unexpected reply {reply['text'][:80]!r}")
        if reply["in"] > config["budget"]["baseline_max_tokens"]:
            raise SetupError(f"baseline is {reply['in']} tokens, too large")
        return f"{reply['in']} tokens, {reply['sec']:.0f}s"

    def python():
        if sys.version_info < (3, 10):
            raise SetupError("needs Python 3.10 or newer")
        return sys.version.split()[0]

    checks = [("python", python), ("opencode", lambda: opencode("--version")), ("agents", agents),
              ("model", model), ("ledger", folder)]
    if not args.offline:
        checks.append(("answer", answer))
    bad = 0
    for name, function in checks:
        try:
            print(f"PASS {name:<9} {function()}", flush=True)
        except (SetupError, OSError) as exc:
            bad += 1
            print(f"FAIL {name:<9} {exc}", flush=True)
    return 1 if bad else 0


def cmd_packet(config, args):
    print(Plan(args.plan).packet(args.task))
    return 0


def cmd_exam(config, args):
    plan = Plan(args.plan)
    questions = [q for q in load_exam(args.exam, plan) if q.get("bank", "main") == "main"]
    if args.task:
        plan.require(args.task)
        questions = [q for q in questions if q["task"] == args.task]
    if not questions:
        raise SetupError("no matching questions in the main bank")
    model = pick_model(config, args.model)
    t0 = time.time()
    passed = run_exam(config, model, plan, questions, args.repeat or config["exam"]["repeat"])[0]
    update_prep(config, plan, verify_sec=time.time() - t0, exam_rounds=1)
    return 0 if passed else 1


def cmd_stress(config, args):
    plan = Plan(args.plan)
    questions = load_exam(args.exam, plan)
    if not args.final:
        questions = [q for q in questions if q.get("bank", "main") == "main"]
    elif not any(q.get("bank") == "reserve" for q in questions):
        raise SetupError("--final needs unseen questions with \"bank\": \"reserve\"")
    absent = [kind for kind in TYPES if kind not in {q["type"] for q in questions}]
    if absent:
        raise SetupError(f"stress needs every question type. Missing: {', '.join(absent)}")
    untested = [task for task, _ in plan.rows if task not in {q["task"] for q in questions}]
    if untested:
        print(f"WARN no questions for: {', '.join(untested)}")
    model = pick_model(config, args.model)
    share = plan_mix(config, plan)
    if share["problem"]:  # said before the exam, because seal would refuse after all that model time
        print(f"WARN mix: {share['problem']}")
    digest = plan.digest()
    # Fewer rounds than configured only on request, because the result can unlock the seal.
    repeat = max(args.repeat or 0, 1 if args.quick else config["exam"]["stress_repeat"])
    t0 = time.time()
    passed, biggest, _ = run_exam(config, model, plan, questions, repeat)
    update_prep(config, plan, verify_sec=time.time() - t0, exam_rounds=1)
    if args.final:
        save_json(plan.meta / "stress.json",
                  {"digest": digest, "passed": passed, "model": model, "largest_input": biggest, "rounds": repeat,
                   "untested": untested, "at": datetime.now().isoformat(timespec="seconds")})
    return 0 if passed else 1


def cmd_diet(config, args):
    """Remove optional lines while the exam still passes."""
    plan = Plan(args.plan)
    plan.require(args.task)
    questions = [q for q in load_exam(args.exam, plan)
                 if q["task"] == args.task and q.get("bank", "main") == "main"]
    if len(questions) < 3:
        raise SetupError(f"diet needs at least 3 main questions about {args.task}")
    model = pick_model(config, args.model)
    repeat = args.repeat or config["exam"]["diet_repeat"]
    t0 = time.time()

    def passes(omit):
        return run_exam(config, model, plan, questions, repeat, omit, quiet=True)

    ok, before, failed = passes(set())
    if not ok:
        update_prep(config, plan, verify_sec=time.time() - t0, exam_rounds=1)
        print(f"FAIL the full packet does not pass yet: {', '.join(failed)}")
        return 1
    constants, intro = plan.optional_lines(args.task)
    optional = list(dict.fromkeys(constants + intro))
    omit, after = set(), before
    if optional:
        ok, size, _ = passes(set(optional))
        if ok:
            omit, after = set(optional), size
        else:
            for line in optional:
                ok, size, failed = passes(omit | {line})
                if ok:
                    omit, after = omit | {line}, size
                print(f"{'drop' if ok else 'keep'} {line[:90]}"
                      + ("" if ok else f"  (needed by {', '.join(failed)})"), flush=True)
    update_prep(config, plan, verify_sec=time.time() - t0, exam_rounds=1)
    path = plan.meta / "diet.json"
    diet = load_json(path, {})
    diet[args.task] = {"task": plan.task_hash(args.task),
                       "omit": [line for line in optional if line in omit]}
    save_json(path, diet)
    print(f"PASS {args.task}: {before} -> {after} tokens, dropped {len(omit)}/{len(optional)} lines")
    for line in optional:
        if line in omit:
            print(f"  dropped: {line[:110]}")
    print("Review the dropped lines: the exam only protects facts it asks about.")
    return 0


def cmd_seal(config, args):
    plan = Plan(args.plan)
    project = Path(args.project).resolve() if args.project else plan.project().resolve()
    if not project.is_dir():
        raise SetupError(f"project folder not found: {project}")
    rows, errors, warns = check_plan.check(plan.folder, project)
    for item in errors:
        print("ERROR", item)
    for item in warns:
        print("WARN ", item)
    if errors:
        return 1
    share = plan_mix(config, plan)
    if share["problem"]:
        print(f"{'WARN ' if share['advisory'] else 'FAIL'} mix: {share['problem']}")
        if not share["advisory"]:
            print("\n".join(mix.describe(share["counts"], share["target"])))
            print("Run `mix suggest`, or give this plan its own share: mix set ... --scope plan --reason \"...\"")
            return 1
    digest = plan.digest()
    stress = load_json(plan.meta / "stress.json", {})
    tested = bool(stress.get("passed")) and stress.get("digest") == digest
    if not tested and not args.untested:
        print("FAIL no passing 'stress --final' for this version of the plan (or use --untested)")
        return 1
    worker_model = stress.get("model") if tested else config.get("model")
    mgr_model, seal_count, prep_entry = finish_plan_prep(
        config, plan, len(rows), worker_model=worker_model,
        override_model=getattr(args, "manager_model", None),
    )
    save_json(plan.meta / "plan.lock.json",
              {"digest": digest, "project": str(project), "tested": tested,
               "model": stress.get("model") if tested else None,
               "manager_model": mgr_model, "seal_count": seal_count,
               "level": share["level"], "target": mix.format_ratio(share["target"]),
               "params": sealed_params(plan, project),
               "at": datetime.now().isoformat(timespec="seconds")})
    print(f"SEALED {len(rows)} tasks, {'tested, rounds: ' + str(stress.get('rounds', '?')) if tested else 'NOT TESTED'}, project {project}")
    print(f"  manager {mgr_model} [{prep_entry['stage']}] | prep work {prep_entry['work_sec']:.0f}s "
          f"(probe {prep_entry['probe_sec']:.0f}s, verify {prep_entry['verify_sec']:.0f}s) | "
          f"wait {prep_entry['wait_sec']:.0f}s | KB reused {prep_entry['probes_reused']}")
    print(f"  level {share['level']} {mix.format_ratio(share['target'])} | "
          f"run/guide/solve {'/'.join(map(str, share['counts']))} tasks")
    if tested and stress.get("untested"):
        print(f"WARN no exam questions for: {', '.join(stress['untested'])}")
    return 0


# ---------- level and settings ----------

def plan_mix(config, plan):
    """Compare the styles of the plan with its target share.

    `advisory` means that a problem is only a warning: the level does not enforce a workflow, the plan is too
    small for a share, work has started (a repair must not be blocked by it), or the plan is from before 0.5.0.
    """
    try:
        own, (level, target) = plan.level(), mix.resolve(config.get("mix"))
    except ValueError as exc:
        raise SetupError(f"mix: {exc}") from exc
    inherited = (level, target)
    if own:
        level, target = own["level"], own["target"]
    counts = mix.count(check_plan.task_info(plan.tasks[task])["style"] for task, _ in plan.rows if task in plan.tasks)
    problem = ""
    if own and (level, target) != inherited and not own["reason"]:
        problem = (f"the plan uses {level} {mix.format_ratio(target)} but the settings say {inherited[0]} "
                   f"{mix.format_ratio(inherited[1])}. Add the reason to the LEVEL line of STATE.md")
    elif not mix.fits(counts, target):
        problem = (f"run/guide/solve is {mix.format_ratio(mix.percent(counts))}, the target of this plan is "
                   f"{mix.format_ratio(target)} (one task of difference per tier is fine)")
    elif not own:
        problem = "STATE.md has no LEVEL line, so the model is not told how much it may decide"
    old = own is None and (plan.meta / "plan.lock.json").is_file()
    advisory = (level in mix.ADVISORY_LEVELS or sum(counts) < mix.MIN_TASKS or old
                or any(mark != " " for _, mark in plan.rows) or problem.startswith("STATE.md has no LEVEL"))
    return {"level": level, "target": target, "source": "plan" if own else "settings", "counts": counts,
            "reason": own["reason"] if own else "", "problem": problem, "advisory": advisory}


def sealed_params(plan, project):
    """Limits of every parameter file, kept in the lock so that the model cannot widen them in the file."""
    out = {}
    for task, section in plan.tasks.items():
        info = check_plan.task_info(section)
        if info["style"] != "params":
            continue
        for name in check_plan.param_files(info):
            path = Path(project) / name
            if path.is_file():  # an earlier task may still have to write it
                out.setdefault(task, {})[name] = check_plan.param_limits(path.read_text(encoding="utf-8-sig"))
    return out


def tunable_numbers(path):
    """Names of numbers in a helper that a person probably tuned: constants and argparse defaults."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, SyntaxError, ValueError):
        return []

    def is_number(node):
        return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)

    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and is_number(node.value):
            names += [target.id for target in node.targets if isinstance(target, ast.Name) and target.id.isupper()]
        elif (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "add_argument" and node.args
              and isinstance(node.args[0], ast.Constant)
              and any(word.arg == "default" and is_number(word.value) for word in node.keywords)):
            names.append(str(node.args[0].value))
    return names


def suggest_mix(plan, share, project):
    """Name the tasks that are easiest to move to a tier that is short. Nothing is changed."""
    gap = dict(zip(mix.TIERS, mix.gaps(share["counts"], share["target"])))
    infos = {task: check_plan.task_info(plan.tasks[task]) for task, mark in plan.rows if task in plan.tasks and mark == " "}
    open_to_ideas = {"code": 3, "transform": 3, "creative": 2, "check": 1}
    out = []

    def candidates(tier_name):
        return [task for task, info in infos.items() if mix.tier(info["style"]) == tier_name
                and info["risk"] != "irreversible" and task not in {line.split(":")[0] for line in out}]

    def move(source, limit, score, text):
        found = sorted(((score(task), task) for task in candidates(source)), key=lambda item: -item[0])
        for points, task in found[:max(0, round(limit))]:
            if points > 0:
                out.append(f"{task}: {infos[task]['style']} -> {text(task)}")

    numbers = {task: sorted({name for ref in check_plan.TOOL_REF.findall(plan.tasks[task])
                             for name in tunable_numbers(project / ref.replace("\\", "/"))}) for task in infos}
    if gap["run"] > 0:
        move("run", max(gap["run"], -gap["guide"]),
             lambda task: 2 * min(len(numbers[task]), 3) + open_to_ideas.get(infos[task]["kind"], 0),
             lambda task: (f"params. Its script has numbers that the model can choose: {', '.join(numbers[task][:4])}"
                           if numbers[task] else "skeleton. Leave the part that depends on the real data as TODO"))
    if gap["solve"] < 0:
        move("guide", -gap["solve"], lambda task: open_to_ideas.get(infos[task]["kind"], 0),
             lambda task: "solve. Give the goal, the limits and 2-3 options, and let the check judge the result")
    if gap["solve"] > 0:
        move("solve", gap["solve"], lambda task: 1, lambda task: "params or steps. Choose the method, leave the values open")
    if gap["run"] < 0:
        move("guide", -gap["run"], lambda task: 4 if infos[task]["kind"] == "setup" else 4 - open_to_ideas.get(infos[task]["kind"], 0),
             lambda task: "script. Finish and test the helper yourself")
    return out


def cmd_mix(config, args):
    """Show, check, suggest or set how much the small model decides."""
    if args.mix_action == "set":
        return set_mix(config, args)
    if not args.plan:
        level, target = mix.resolve(config.get("mix"))
        print(f"level {level}  target run:guide:solve {mix.format_ratio(target)}  from {config.get('mix_source', 'default')}")
        for name, share in mix.LEVELS.items():
            print(f"  {'*' if name == level else ' '} {name:<9} {mix.format_ratio(share)}")
        return 0
    plan = Plan(args.plan)
    share = plan_mix(config, plan)
    print(f"level {share['level']}  target run:guide:solve {mix.format_ratio(share['target'])}  from {share['source']}"
          + (f"  reason: {share['reason']}" if share["reason"] else ""))
    print("\n".join(mix.describe(share["counts"], share["target"])))
    if args.mix_action == "suggest":
        project = Path(args.project).resolve() if args.project else plan.project()
        lines = [] if mix.fits(share["counts"], share["target"]) else suggest_mix(plan, share, project)
        print("\n".join(lines) or "nothing to change")
        print("These are suggestions. Do not split or merge tasks only to reach the number.")
        return 0
    if share["problem"]:
        print(f"{'WARN ' if share['advisory'] else 'FAIL'} {share['problem']}")
    else:
        print("PASS")
    return 1 if args.mix_action == "check" and share["problem"] and not share["advisory"] else 0


def set_mix(config, args):
    """Write a level or a share to the settings of the user, of the project, or to STATE.md."""
    try:
        if args.value in mix.LEVELS:
            if args.level and args.level != args.value:
                raise SetupError("give a level or a share with --level, not two levels")
            level, target = args.value, mix.LEVELS[args.value]
        else:
            level, target = args.level or mix.DEFAULT_LEVEL, mix.parse_ratio(args.value)
    except ValueError as exc:
        raise SetupError(f"{exc}, or one of {', '.join(mix.LEVELS)}") from exc
    if args.scope == "plan":
        plan = Plan(args.dir or Path.cwd())
        reason = args.reason or ""
        if (level, target) != mix.resolve(config.get("mix")) and not reason.strip():
            raise SetupError("this differs from the settings, so the plan needs --reason \"why\"")
        raw = plan.state_path.read_bytes().decode("utf-8")
        newline = "\r\n" if "\r\n" in raw else "\n"
        try:
            text = mix.write_header(raw.replace("\r\n", "\n"), mix.format_header(level, target, reason))
        except ValueError as exc:
            raise SetupError(str(exc)) from exc
        write_atomic(plan.state_path, text.replace("\n", newline))
        print(f"plan: {mix.format_header(level, target, reason)}\nTest and seal the plan again.")
        return 0
    path, data = settings_file(args.scope, args.dir)
    target_text = "" if target == mix.LEVELS[level] else mix.format_ratio(target)
    for name, value in (("mix.level", level), ("mix.target", target_text)):
        data = settings.change(data, name, value, args.scope)
    save_json(path, data)
    print(f"{args.scope}: {level} {mix.format_ratio(target)}  ({path})")
    return 0


def settings_file(scope, folder=None):
    """Return (path, content) of one settings layer."""
    if scope == "user":
        return CONFIG, load_json(CONFIG)
    root = Path(folder or Path.cwd()).resolve()
    if not root.is_dir():
        raise SetupError(f"folder not found: {root}")
    path = root.joinpath(*settings.PROJECT_FILE)
    return path, load_json(path, {})


def project_settings(args):
    """Find the project settings for a command. Return (path, content) or (None, {})."""
    plan, cwd = getattr(args, "plan", None), Path.cwd().resolve()
    if getattr(args, "scope", None) == "plan":  # mix set --scope plan --dir PLAN
        plan = args.dir or cwd
    folders = [getattr(args, "project", None)]
    if getattr(args, "lab", None):  # <project>/lab/<name>
        folders.append(Path(args.lab).resolve().parent.parent)
    if plan:
        folder = Path(plan).resolve()
        folders += [load_json(folder / ".local_llm" / "plan.lock.json", {}).get("project"), folder]
        folders += [cwd] if folder.is_relative_to(cwd) else []
    else:
        folders.append(cwd)
    for folder in filter(None, folders):
        path = Path(folder).resolve().joinpath(*settings.PROJECT_FILE)
        if path.is_file():
            return path, load_json(path)
    return None, {}


def load_config(args):
    """The settings that apply to this command: default, then user, then project."""
    user = load_json(CONFIG)
    path, project = project_settings(args)
    try:
        config, source = settings.combine(user, project)
    except settings.SettingsError as exc:
        raise SetupError(f"{path or CONFIG}: {exc}") from exc
    config["mix_source"] = next((name for name in ("project", "user")
                                 if name in (source["mix.level"], source["mix.target"])), "default")
    return config


def parse_value(text):
    """Numbers, true/false and lists are JSON. Everything else is plain text."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def cmd_config(_, args):
    """Show or change settings. It reads the files itself, so it can also repair a broken one."""
    action, scope = args.config_action, args.scope
    if action == "validate":
        bad = 0
        for name in (scope,) if scope else ("user", "project"):
            path, data = settings_file(name, args.dir)
            found = settings.problems(data, name)
            bad += len(found)
            print(f"{'FAIL' if found else 'PASS'} {name:<8} {path}{'' if path.is_file() else '  (no file, nothing set)'}")
            for item in found:
                print(f"  {item}")
        return 1 if bad else 0
    if action in ("list", "get"):
        user, project = settings_file("user")[1], settings_file("project", args.dir)[1]
        merged, source = settings.combine(user, project)
        flat = settings.flatten(merged)
        names = [args.key] if action == "get" else list(settings.SPEC)
        shown = [name for name in flat if any(name == key or name.startswith(key + ".") for key in names)]
        if not shown:
            settings.check_key(names[0], "user")
            print(f"{names[0]} is not set")
            return 0
        for name in shown:
            spec = settings.ALL.get(name)
            note = f"  {spec.about}{'' if spec.project else '  (user only)'}" if spec else ""
            print(f"{name} = {json.dumps(flat[name], ensure_ascii=False)}  [{source.get(name, 'default')}]{note}")
        return 0
    path, data = settings_file(scope, args.dir)
    if action == "set":
        allowed = None
        if scope == "project":
            patterns = settings.combine(settings_file("user")[1])[0]["allowed_models"]

            def allowed(model):
                return any(fnmatch.fnmatchcase(model, pattern) for pattern in patterns)

        data = settings.change(data, args.key, parse_value(args.value), scope, allowed)
        settings.combine(*((data,) if scope == "user" else (settings_file("user")[1], data)))  # refuse a broken result
    else:
        if scope == "user" and any(args.key in (name, name.split(".")[0]) for name in settings.INSTALLER):
            raise SetupError(f"{args.key} belongs to install.py")
        if not settings.remove(data, args.key):
            print(f"{args.key} was not set in {path}")
            return 0
    save_json(path, data)
    print(f"{scope}: {args.key} {'= ' + args.value if action == 'set' else 'removed'}  ({path})")
    return 0


def cmd_agents(config, args):
    """Add, refresh or remove the block of this kit in AGENTS.md of the project. Other text is not touched."""
    plan = Plan(args.plan)
    project = Path(args.project).resolve() if args.project else plan.project().resolve()
    if not project.is_dir():
        raise SetupError(f"project folder not found: {project}")
    path = project / "AGENTS.md"
    raw = path.read_bytes().decode("utf-8-sig") if path.is_file() else ""
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    starts, ends = text.count(AGENTS_START), text.count(AGENTS_END)
    if starts != ends or starts > 1 or starts and text.index(AGENTS_START) > text.index(AGENTS_END):
        raise SetupError(f"{path}: the markers {AGENTS_START} and {AGENTS_END} do not form one block. Repair it by hand")
    before, after = (text.split(AGENTS_START)[0], text.split(AGENTS_END)[1]) if starts else (text, "")
    if args.remove:
        if not starts:
            print(f"no block of this kit in {path}")
            return 0
        rest = "\n\n".join(part.strip("\n") for part in (before, after) if part.strip())
        if rest:
            write_atomic(path, (rest + "\n").replace("\n", newline))
        else:
            path.unlink()  # the file held nothing but our block
        print(f"removed the block from {path}")
        return 0
    share = plan_mix(config, plan)
    where = plan.folder.relative_to(project).as_posix() if plan.folder.is_relative_to(project) else plan.folder.as_posix()
    block = AGENTS_TEMPLATE.read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
    for name, value in (("{{PLAN}}", where), ("{{LEVEL}}", f"{share['level']} {mix.format_ratio(share['target'])}"),
                        ("{{TOOL}}", Path(__file__).resolve().as_posix())):
        block = block.replace(name, value)
    block = f"{AGENTS_START}\n{block}\n{AGENTS_END}"
    if starts:
        text = before + block + after
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
    write_atomic(path, text.replace("\n", newline))
    print(f"{'updated' if starts else 'added'} the block in {path}")
    return 0


# ---------- worker ETA ----------

def format_duration(seconds):
    sec = max(0, int(round(float(seconds))))
    if sec < 60:
        return f"{sec}s"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"{mins}m{rem:02d}s"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours}h{rem_mins:02d}m"


def format_clock(ts, ref_ts=None):
    target = datetime.fromtimestamp(ts).astimezone()
    ref = datetime.fromtimestamp(ref_ts if ref_ts is not None else time.time()).astimezone()
    if target.date() == ref.date():
        return target.strftime("%H:%M:%S")
    return target.strftime("%m-%d %H:%M:%S")


def clamp(value, low=ETA_PACE_MIN, high=ETA_PACE_MAX):
    return max(low, min(high, float(value)))


def eta_pace(plan_rows, shared_rows, model, min_evidence=3):
    """Calibrate wall-clock speed factor from finished runs (this plan first, then history)."""
    plan_ratios = [
        run["sec"] / run["estimate"]
        for run in ledger.task_runs(plan_rows or [])
        if run.get("result") == "pass" and run.get("timing_ok") and run.get("estimate") and run.get("sec", 0) > 0
    ]
    if plan_ratios:
        return round(clamp(median(plan_ratios)), 2), "plan"
    hist_ratios = [
        run["sec"] / run["estimate"]
        for run in ledger.task_runs(shared_rows or [])
        if (not model or run.get("model") == model)
        and run.get("result") == "pass" and run.get("timing_ok")
        and run.get("estimate") and run.get("sec", 0) > 0
    ]
    if len(hist_ratios) >= max(1, int(min_evidence)):
        return round(clamp(median(hist_ratios)), 2), "history"
    return 1.0, "estimate"


def task_eta_sec(plan, task, model, hist_runs, pace):
    info = check_plan.task_info(plan.tasks[task])
    if info.get("estimate"):
        return round(max(1.0, float(info["estimate"]) * pace), 1), "estimate"
    same_style = [
        r["sec"] for r in hist_runs
        if r.get("kind") == info["kind"] and r.get("style") == info["style"]
        and (not model or r.get("model") == model)
        and r.get("result") == "pass" and r.get("timing_ok") and r.get("sec", 0) > 0
    ]
    if same_style:
        return round(max(1.0, float(median(same_style))), 1), "history"
    same_kind = [
        r["sec"] for r in hist_runs
        if r.get("kind") == info["kind"]
        and (not model or r.get("model") == model)
        and r.get("result") == "pass" and r.get("timing_ok") and r.get("sec", 0) > 0
    ]
    if same_kind:
        return round(max(1.0, float(median(same_kind))), 1), "history"
    return round(DEFAULT_TASK_EST_SEC * pace, 1), "default"


def build_eta_snapshot(config, plan, model, current_task=None, elapsed_sec=0.0,
                       shared_rows=None, plan_rows=None, state="running", now=None):
    now = time.time() if now is None else float(now)
    plan_rows = ledger.read(plan.meta) if plan_rows is None else plan_rows
    shared_rows = ledger.read(ledger.shared_dir(config)) if shared_rows is None else shared_rows
    pace, pace_src = eta_pace(plan_rows, shared_rows, model, config.get("min_evidence", 3))
    hist_runs = ledger.task_runs(shared_rows)

    total_tasks = len(plan.rows)
    done_tasks = sum(1 for _, mark in plan.rows if mark in ("x", "~"))
    open_tasks = [t for t, mark in plan.rows if mark == " "]
    task_est, task_src = (0.0, "none")
    future_tasks = open_tasks
    if current_task and current_task in plan.tasks:
        task_est, task_src = task_eta_sec(plan, current_task, model, hist_runs, pace)
        future_tasks = [t for t in open_tasks if t != current_task]
    future_sec = sum(task_eta_sec(plan, t, model, hist_runs, pace)[0] for t in future_tasks)

    elapsed = max(0.0, float(elapsed_sec))
    overdue = bool(current_task) and elapsed > task_est
    overdue_sec = max(0.0, elapsed - task_est) if current_task else 0.0
    rem_sec = (max(0.0, task_est - elapsed) if current_task else 0.0) + future_sec
    return {
        "updated_at": ledger.stamp(now),
        "state": state,
        "task": current_task or "",
        "model": model or "",
        "tasks_done": done_tasks,
        "tasks_total": total_tasks,
        "tasks_left": len(open_tasks),
        "elapsed_sec": round(elapsed, 1),
        "current_est_sec": round(task_est, 1),
        "future_sec": round(future_sec, 1),
        "rem_sec": round(rem_sec, 1),
        "overdue": overdue,
        "overdue_sec": round(overdue_sec, 1),
        "eta": ledger.stamp(now + rem_sec),
        "eta_clock": format_clock(now + rem_sec, now),
        "pace": pace,
        "source": pace_src if pace_src != "estimate" or task_src == "none" else task_src,
    }


def tick_eta_snapshot(ctx, elapsed_sec, now=None):
    """Fast pure-arithmetic whole-plan ETA update for live progress ticks (no ledger disk reads)."""
    now = time.time() if now is None else float(now)
    elapsed = max(0.0, float(elapsed_sec))
    est = float(ctx["current_est_sec"])
    overdue = elapsed > est
    overdue_sec = max(0.0, elapsed - est)
    rem_sec = max(0.0, est - elapsed) + float(ctx["future_sec"])
    return {
        **ctx,
        "updated_at": ledger.stamp(now),
        "state": "running",
        "elapsed_sec": round(elapsed, 1),
        "rem_sec": round(rem_sec, 1),
        "overdue": overdue,
        "overdue_sec": round(overdue_sec, 1),
        "eta": ledger.stamp(now + rem_sec),
        "eta_clock": format_clock(now + rem_sec, now),
    }


def record_eta(plan, event, snap, note=""):
    """Persist latest whole-plan ETA snapshot (eta.json) and append one timestamped line to eta.log."""
    plan.meta.mkdir(parents=True, exist_ok=True)
    save_json(plan.meta / "eta.json", snap)
    ts = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    task = snap.get("task") or "-"
    plus = "+" if snap.get("overdue") else ""
    over = f", +{format_duration(snap['overdue_sec'])}" if snap.get("overdue") else ""
    line = (
        f"{ts} | {event:<10} | {task:<6} | "
        f"eta {snap.get('eta_clock', '-')}{plus} | "
        f"{snap.get('tasks_left', 0)} left (~{format_duration(snap.get('rem_sec', 0))}{over}) | "
        f"pace {snap.get('pace', 1.0):.2f}x [{snap.get('source', 'estimate')}]"
        + (f" | {note}" if note else "")
    )
    with (plan.meta / "eta.log").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
    return line


def format_eta_tick(snap):
    plus = "+" if snap.get("overdue") else ""
    return f"ETA {snap['eta_clock']}{plus}"


def cmd_status(config, args):
    plan = Plan(args.plan)
    count = {mark: sum(1 for _, m in plan.rows if m == mark) for mark in " x~?!"}
    print(f"passed {count['x']}  waiting for a person {count['~']}  breakdown {count['?']}  blocked {count['!']}  left {count[' ']}")
    own = plan.level()
    if own:
        print(f"level: {own['level']} {mix.format_ratio(own['target'])}")
    upcoming = plan.next_task()
    print(f"next: {upcoming or 'DONE'}")
    if count[" "] > 0:
        model = load_json(plan.meta / "plan.lock.json", {}).get("model") or config.get("model", "")
        snap = build_eta_snapshot(config, plan, model, current_task=upcoming, state="status")
        print(f"eta: {snap['tasks_left']} left (~{format_duration(snap['rem_sec'])}, "
              f"pace {snap['pace']:.2f}x [{snap['source']}]) -> finish ~{snap['eta_clock']}")
    return 0


def cmd_next(config, args):
    """Show the next task to an interactive runner and start its clock."""
    plan = Plan(args.plan)
    plan.verify_seal()
    task = plan.next_task()
    if not task:
        print("ALL TASKS DONE")
        return 0
    path = plan.meta / "open.json"
    run = load_json(path, {})
    if run.get("task") != task:
        preflight(config, plan, task)
    if run.get("task") == task:
        run["timing_ok"] = False  # shown twice, so the time may include a pause
    else:
        run = {**new_run(config, plan, task, "runner", None), "task": task}
    idea = pick_idea(config, pick_model(config), plan, task, run)
    save_json(path, run)
    print(plan.packet(task) + idea)
    guide = attempt_state(plan, task)["guide"]
    if guide:
        print(guide)
    print(f"When finished, run exactly:\n"
          f'python -X utf8 "{Path(__file__).resolve()}" done "{plan.folder}" {task}')
    return 0


def require_next(plan, task):
    plan.require(task)
    upcoming = plan.next_task()
    if task != upcoming:
        raise SetupError(f"the next task is {upcoming or 'DONE'}, not {task}")


def cmd_done(config, args):
    plan = Plan(args.plan)
    plan.verify_seal()
    require_next(plan, args.task)
    path = plan.meta / "open.json"
    run = load_json(path, {})
    if run.get("task") != args.task:
        raise SetupError(f"{args.task} was not started. Run: next")
    run["said"] = (args.note or "")[:400]
    try:
        passed, text = settle(config, plan, args.task, run)
    except Blocked:
        path.unlink(missing_ok=True)
        raise
    print(f"{'PASS' if passed else 'FAIL'} {args.task}")
    if passed:
        path.unlink(missing_ok=True)
        return 0
    if text.startswith("REWIND:"):
        path.unlink(missing_ok=True)
        print(f"Rewound to {text.split(':', 1)[1]}. Run: next")
        return 0
    # The clock of the next attempt starts now. The file snapshot stays from the first one.
    save_json(path, {**run, "start": time.time(), "in": 0, "out": 0, "model_sec": 0.0, "work_sec": 0.0, "timing_ok": True})
    print(text)
    print('Then run the same done command and add: --note "cause and fix in one sentence"')
    return 1


def ask_worker(config, model, plan, task, packet, run, session_id=None, fallback_packet=None, eta_ctx=None):
    """One worker session. Stops on anything that makes the result impossible to trust."""
    state, digest = plan.state_path.read_bytes(), plan.digest()
    skey = session_key(plan, task)

    def on_progress(seconds):
        if not eta_ctx:
            return ""
        snap = tick_eta_snapshot(eta_ctx, seconds)
        record_eta(plan, "tick", snap)
        return format_eta_tick(snap)

    reply = call_model(config, model, "work", WORK_MESSAGE, plan.project(), packet,
                       limit=time_limit(config, plan, task), label=task, session_id=session_id,
                       on_progress=on_progress if eta_ctx else None)
    if session_id and reply.get("error") and not reply.get("out") and not reply.get("timeout"):
        # Resuming a stale/missing session failed before output; retry once with a fresh session and full packet.
        print(f"WARN {task}: session {session_id} could not be resumed, starting fresh", flush=True)
        drop_session(plan, skey)
        reply = call_model(config, model, "work", WORK_MESSAGE, plan.project(), fallback_packet or packet,
                           limit=time_limit(config, plan, task), label=task, session_id=None,
                           on_progress=on_progress if eta_ctx else None)
    add_reply(run, reply)
    run["timeout"] = reply["timeout"]
    run["session"] = reply.get("session")
    run["in_peak"] = reply["in"]
    err_note = f" | err={reply['error']}" if reply["error"] else ""
    print(f"  📊 stats: {short_model(model)} | in={reply['in']} | out={reply['out']}"
          f" | work={reply['work_sec']:.0f}s | wait={reply['sec'] - reply['work_sec']:.0f}s{err_note}", flush=True)
    tail_lines = [line.rstrip() for line in reply["text"].splitlines() if line.strip()][-5:]
    if tail_lines:
        print("  reply:", flush=True)
        for line in tail_lines:
            print(f"    | {line}", flush=True)
    if reply["in"] > config["budget"]["work_warn_tokens"]:
        print(f"WARN {task}: context reached {reply['in']} tokens. Split the task or give less to read")
    tries = attempt_state(plan, task)
    number, stage = tries["count"] + 1, tries["stage"]
    if plan.state_path.read_bytes() != state or plan.digest() != digest:
        drop_session(plan, skey)
        log_attempt(config, plan, task, run, number, stage, "error", {"error_type": "plan_changed"})
        raise SetupError(f"{task}: the model changed the plan files. Stopped for review")
    if reply["timeout"] and not reply["stopped"]:
        drop_session(plan, skey)
        log_attempt(config, plan, task, run, number, stage, "timeout", {"error_type": "timeout"})
        # A retry would collide with the old session in the same files.
        raise SetupError(f"{task}: timed out and the session could not be stopped. Run: opencode service restart")
    if reply["error"] and not reply["out"] and not reply["timeout"]:
        # A dead connection is not the model's mistake, so it does not use up an attempt.
        raise SetupError(f"{task}: the model did not answer: {reply['error']}")


def refine_once(config, model, plan, task, packet, run):
    """One optional improvement of a creative result. A worse result is rolled back."""
    text = (load_direction(plan, task) or {}).get("refine")
    if not text or run["before"] is None or not run_check(config, plan, task)["passed"]:
        return
    root, allow = plan.project(), check_plan.task_info(plan.tasks[task])["allow"]
    before_snap = take_snapshot(config, plan, task)
    paths = [root / name for name in before_snap if guard.allowed(name, allow)]
    if sum(path.stat().st_size for path in paths) > REFINE_BACKUP:
        print(f"WARN {task}: result is too large to back up, so it was not refined")
        return
    backup = {path: path.read_bytes() for path in paths}
    ask_worker(config, model, plan, task, f"{packet}\n## Already done\nThe task is finished and its check "
               f"passes. Do not start again. Improve the result once:\n{text}\n", run)
    after_snap = take_snapshot(config, plan, task) or {}
    _, extra_refine = guard.compare(before_snap, after_snap, allow)
    if extra_refine:
        quarantine_files(plan, f"{task}-{run['id']}-refine", extra_refine)
    if not run_check(config, plan, task)["passed"]:
        new_allowed = [name for name in after_snap if name not in before_snap and guard.allowed(name, allow)]
        if new_allowed:
            quarantine_files(plan, f"{task}-{run['id']}-refine-rollback", new_allowed)
        for path, data in backup.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        print(f"{task}: the refinement broke the check, so the first result was restored")


def work_task(config, model, plan, task, shared_rows=None):
    """Give the task to the model in fresh sessions until its check passes."""
    if not attempt_state(plan, task)["count"]:
        preflight(config, plan, task)
    run = new_run(config, plan, task, "work", model)
    while True:
        skey = session_key(plan, task)
        existing = load_sessions(plan).get(skey, {}).get("id") if skey and not attempt_state(plan, task)["count"] else None
        mode_note = f"continue {skey} -> {existing}" if existing else (f"fresh ({skey})" if skey else "fresh")
        eta_ctx = build_eta_snapshot(config, plan, model, current_task=task, elapsed_sec=0.0,
                                     shared_rows=shared_rows, state="running")
        record_eta(plan, "task_start", eta_ctx, f"attempt {attempt_state(plan, task)['count'] + 1}")
        print("------------------------------------", flush=True)
        print(f"🚀 === [{task}] model={short_model(model)} | attempt {attempt_state(plan, task)['count'] + 1}/{config['max_attempts']} | "
              f"limit {time_limit(config, plan, task)}s | session={mode_note} ===", flush=True)
        print(f"⏱️  ETA: {eta_ctx['tasks_left']} left (~{format_duration(eta_ctx['rem_sec'])}, "
              f"pace {eta_ctx['pace']:.2f}x [{eta_ctx['source']}]) -> {eta_ctx['eta_clock']}", flush=True)
        idea = pick_idea(config, model, plan, task, run)
        full_packet = plan.packet(task) + idea
        packet = (plan.packet(task, continued=True) + idea) if existing else full_packet
        guide = attempt_state(plan, task)["guide"]
        suffix = f"\n{guide}" if guide else ""
        ask_worker(config, model, plan, task, packet + suffix, run,
                   session_id=existing, fallback_packet=full_packet + suffix, eta_ctx=eta_ctx)
        if idea:
            refine_once(config, model, plan, task, packet, run)
        passed, text = settle(config, plan, task, run)
        note = " (after timeout; check succeeded)" if passed and run.get("timeout") else ""
        icon = "✅" if passed else "❌"
        print(f"{icon} [{'PASS' if passed else 'FAIL'} {task}{note}]", flush=True)
        next_open = next((t for t, m in plan.rows if m == " "), None)
        if passed:
            after_eta = build_eta_snapshot(config, plan, model, current_task=next_open, elapsed_sec=0.0,
                                           shared_rows=shared_rows, state="running" if next_open else "done")
            record_eta(plan, "task_pass", after_eta)
            if next_open:
                print(f"⏱️  ETA updated: {after_eta['tasks_left']} left (~{format_duration(after_eta['rem_sec'])}, "
                      f"pace {after_eta['pace']:.2f}x [{after_eta['source']}]) -> {after_eta['eta_clock']}", flush=True)
            return run["id"]
        if text.startswith("REWIND:"):
            target = text.split(":", 1)[1]
            after_eta = build_eta_snapshot(config, plan, model, current_task=next_open, elapsed_sec=0.0,
                                           shared_rows=shared_rows, state="running")
            record_eta(plan, "rewind", after_eta, f"{task} -> {target}")
            print(f"⏱️  ETA updated (rewind to {target}): {after_eta['tasks_left']} left "
                  f"(~{format_duration(after_eta['rem_sec'])}, pace {after_eta['pace']:.2f}x) -> "
                  f"{after_eta['eta_clock']}", flush=True)
            return run["id"]
        retry_eta = build_eta_snapshot(config, plan, model, current_task=task, elapsed_sec=0.0,
                                       shared_rows=shared_rows, state="retrying")
        record_eta(plan, "task_fail", retry_eta, f"attempt {attempt_state(plan, task)['count']} failed; retrying")
        print(f"⏱️  ETA updated (retry): {retry_eta['tasks_left']} left "
              f"(~{format_duration(retry_eta['rem_sec'])}) -> {retry_eta['eta_clock']}", flush=True)
        summary_lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("##")][-3:]
        for line in summary_lines:
            print(f"  why: {line}", flush=True)
        run.update({"start": time.time(), "model_sec": 0.0, "work_sec": 0.0, "in": 0, "out": 0, "said": ""})


def cmd_work(config, args):
    plan = Plan(args.plan)
    plan.verify_seal()
    model = pick_model(config, args.model)
    if args.task:
        require_next(plan, args.task)
    checkpoint = re.search(r"^\*\*(?:โหมด|MODE):\*\*\s*CHECKPOINT", plan.state, re.M)
    task = plan.next_task()
    if not task:
        print("ALL TASKS DONE")
        return 0
    sweep_tmp(plan.project())
    shared_rows = ledger.read(ledger.shared_dir(config))
    initial_eta = build_eta_snapshot(config, plan, model, current_task=task, elapsed_sec=0.0,
                                     shared_rows=shared_rows, state="running")
    record_eta(plan, "start", initial_eta)
    print(f"📅 ETA: {initial_eta['tasks_left']}/{initial_eta['tasks_total']} tasks left "
          f"(~{format_duration(initial_eta['rem_sec'])}, pace {initial_eta['pace']:.2f}x [{initial_eta['source']}]) "
          f"-> finish ~{initial_eta['eta_clock']}", flush=True)
    finished = set()
    try:
        while task:
            finished.add(work_task(config, model, plan, task, shared_rows=shared_rows))
            following = plan.next_task()
            if not args.all:
                break
            if checkpoint and following and check_plan.order(following)[0] > check_plan.order(task)[0]:
                print(f"CHECKPOINT: {task.split('.')[0]} is finished. Review it before {following}")
                break
            task = following
    except Blocked as exc:
        stopped_eta = build_eta_snapshot(config, plan, model, current_task=None, elapsed_sec=0.0,
                                         shared_rows=shared_rows, state="blocked")
        record_eta(plan, "blocked", stopped_eta, str(exc).splitlines()[0][:120])
        raise
    except SetupError as exc:
        stopped_eta = build_eta_snapshot(config, plan, model, current_task=task, elapsed_sec=0.0,
                                         shared_rows=shared_rows, state="stopped")
        record_eta(plan, "stopped", stopped_eta, str(exc).splitlines()[0][:120])
        raise
    upcoming = plan.next_task()
    final_now = time.time()
    if not upcoming:
        done_eta = build_eta_snapshot(config, plan, model, current_task=None, elapsed_sec=0.0,
                                      shared_rows=shared_rows, state="done", now=final_now)
        record_eta(plan, "done", done_eta, f"planned {initial_eta['eta_clock']}")
        print(f"🏁 ALL DONE at {format_clock(final_now, final_now)} (initial ETA {initial_eta['eta_clock']})", flush=True)
    else:
        paused_eta = build_eta_snapshot(config, plan, model, current_task=upcoming, elapsed_sec=0.0,
                                        shared_rows=shared_rows, state="paused", now=final_now)
        record_eta(plan, "paused", paused_eta, f"next {upcoming}")
    print("\n" + ledger.report([row for row in ledger.read(plan.meta) if row["run"] in finished], True))
    print(f"next: {upcoming or 'DONE'}")
    return 0


def cmd_repeat(config, args):
    """Open a finished plan again for new data. The plan itself does not change, so the seal stays valid."""
    plan = Plan(args.plan)
    plan.verify_seal()
    left = [task for task, mark in plan.rows if mark not in "x~"]
    if left and not args.restart:
        raise SetupError(f"{', '.join(left)} not finished. Finish the plan first, or use --restart to drop this run")
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    raw = plan.state_path.read_bytes().decode("utf-8")
    write_atomic(plan.meta / "history" / f"STATE-{stamp}.md", raw)
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = re.sub(r"^(\|\s*\[)[x~?!](\]\s*\|\s*P\d)", r"\g<1> \g<2>", raw.replace("\r\n", "\n"), flags=re.M)
    text = re.sub(r"^(\*\*(?:TASK ถัดไป|NEXT TASK):\*\*)[^\n]*", rf"\g<1> {plan.rows[0][0]}", text, count=1, flags=re.M)
    # The log rows of the last run are in the history now. Without this the file would grow with every repeat.
    text = re.sub(r"^\| \d{4}-\d\d-\d\d \d\d:\d\d \|[^\n]*\n?", "", text, flags=re.M)
    write_atomic(plan.state_path, text.replace("\n", newline))
    for name in ("attempts.json", "sessions.json", "rewinds.json", "repairs.json", "open.json"):
        (plan.meta / name).unlink(missing_ok=True)
    blocked = plan.folder / "BLOCKED.md"
    if blocked.is_file():
        os.replace(blocked, plan.meta / "history" / f"BLOCKED-{stamp}.md")
    plan.reload()
    plan.verify_seal()
    risky = [task for task, body in plan.tasks.items() if check_plan.task_info(body)["risk"] == "irreversible"]
    if risky:
        print(f"WARN these tasks cannot be undone and will run again: {', '.join(risky)}")
    print(f"REOPENED {len(plan.rows)} tasks for new data. NEXT: work {plan.folder} --all")
    return 0


def cmd_unblock(config, args):
    plan = Plan(args.plan)
    plan.verify_seal()
    if dict(plan.rows).get(args.task) != "!":
        raise SetupError(f"{args.task} is not blocked")
    path = plan.meta / "repairs.json"
    repairs = load_json(path, {})
    count = 0 if args.approved else repairs.get(args.task, 0)
    if not args.approved and attempt_state(plan, args.task).get("violation"):
        raise SetupError(f"{args.task} changed protected files. Show the user, then use --approved")
    if count >= config["max_repairs"]:
        raise SetupError(f"{args.task} was repaired {count} times already. Ask the user, then use --approved")
    save_json(path, {**repairs, args.task: count + 1})
    set_attempt_state(plan, args.task, None)
    drop_session(plan, session_key(plan, args.task))
    (plan.meta / "open.json").unlink(missing_ok=True)
    blocked = plan.folder / "BLOCKED.md"
    if blocked.is_file():
        os.replace(blocked, plan.meta / f"blocked-{args.task}-{datetime.now():%Y%m%d-%H%M%S}.md")
    plan.record(args.task, " ", "ปลดบล็อก", "แก้แผนแล้ว")
    print(f"{args.task} is open again")
    return 0


def cmd_idea(config, args):
    """Try the idea stage alone, or draw the decisions for a person."""
    plan = Plan(args.plan)
    plan.require(args.task)
    data = load_direction(plan, args.task)
    if data is None:
        raise SetupError(f"{args.task} is not a creative task")
    if args.diagram:
        print(creative.diagram(data))
    else:
        print(pick_idea(config, pick_model(config, args.model), plan, args.task, fresh=True))
    return 0


def cmd_review(config, args):
    """A person accepts a creative result or sends it back with a note."""
    plan = Plan(args.plan)
    plan.verify_seal()
    if dict(plan.rows).get(args.task) != "~":
        raise SetupError(f"{args.task} is not waiting for a person")
    if args.verdict == "redo" and not args.note:
        raise SetupError('redo needs --note "what to change"')
    notes = load_json(plan.meta / "review.json", {})
    notes.pop(args.task, None)
    if args.verdict == "redo":
        notes[args.task] = args.note
        ideas = load_json(plan.meta / "ideas.json", {})
        ideas.pop(args.task, None)
        save_json(plan.meta / "ideas.json", ideas)
    save_json(plan.meta / "review.json", notes)
    plan.record(args.task, "x" if args.verdict == "accept" else " ",
                "คนตรวจแล้ว" if args.verdict == "accept" else "ให้ทำใหม่", args.note or "-")
    print(f"{args.task}: {args.verdict}")
    return 0


def cmd_report(config, args):
    folder = Plan(args.plan).meta if args.plan else ledger.shared_dir(config)
    print(ledger.report(ledger.read(folder, include_prep=True), bool(args.plan)))
    return 0


def cmd_learn(config, args):
    """Print advice for the next plan. With a plan, also list fixes the model found itself."""
    if not args.plan:
        ensure_active_prep(config)
    folder = ledger.shared_dir(config)
    lines = ledger.lessons(ledger.read(folder, include_prep=True), config["min_evidence"])
    kb_line = kb.topic_summary(folder)
    if kb_line:
        lines = [*lines, kb_line]
    text = "# Lessons from measured runs\n\n" + ("\n".join(lines) or "Not enough runs yet.") + "\n"
    write_atomic(folder / "lessons.md", text)
    print(text)
    if args.plan:
        rows = ledger.read(Plan(args.plan).meta)
        found, chosen = ledger.proposals(rows), ledger.choices(rows)
        print("## Candidates for playbook.json\n\n" + ("\n".join(found) or "none"))
        if chosen:
            print("\n## Values that the model chose (candidates for a condition in code)\n\n" + "\n".join(chosen))
    return 0


def cmd_prep(config, args):
    if args.prep_action == "start":
        if args.plan and not Path(args.plan).exists():
            raise SetupError(f"folder not found: {args.plan}")
        _, meta = prep_meta_folder(args.plan)
        stage = args.stage or ("repair" if meta is not None and (meta / "plan.lock.json").is_file() else "initial")
        state = start_prep(config, args.plan, stage=stage, manager_model=args.manager_model or "")
        model_note = f" model={state['manager_model']}" if state["manager_model"] else ""
        print(f"PREP STARTED run={state['run']} stage={state['stage']}{model_note}")
        return 0
    _, meta = prep_meta_folder(args.plan)
    state = (load_json(meta / "prep.json", {}) if meta is not None and (meta / "prep.json").is_file()
             else load_json(active_prep_file(config), {}))
    if not state.get("run"):
        print("no active manager prep timer")
        return 0
    elapsed = max(0.0, time.time() - float(state.get("start", time.time())))
    print(f"PREP {state['run']} [{state.get('stage', 'initial')}]  elapsed {elapsed:.0f}s  "
          f"probe {state.get('probe_sec', 0):.1f}s  verify {state.get('verify_sec', 0):.1f}s  "
          f"exams {state.get('exam_rounds', 0)}  reused {state.get('probes_reused', 0)}  "
          f"recorded {state.get('probes_recorded', 0)}")
    return 0


def print_probe_card(card, shared, show_snippet=False):
    ver = f" ({card['tool_version']})" if card.get("tool_version") else ""
    snip = f" | snippet: {card['topic']}/{card['key']}" if card.get("snippet") else ""
    print(f"[{card['topic']}/{card['key']}] os={card.get('os', 'any')}{ver} reused={card.get('reuse_count', 0)}x{snip}")
    print(f"  fact: {card['fact']}")
    if card.get("gotcha"):
        print(f"  gotcha: {card['gotcha']}")
    if card.get("verify_cmd"):
        print(f"  verify: {card['verify_cmd']}")
    if show_snippet and card.get("snippet"):
        spath = shared / card["snippet"]
        if spath.is_file():
            print("  code:")
            for line in spath.read_text(encoding="utf-8").splitlines():
                print(f"    {line}")


def resolve_probe_project(plan_arg):
    if not plan_arg:
        return None
    pdir = Path(plan_arg).resolve()
    if not pdir.exists():
        raise SetupError(f"folder not found: {pdir}")
    return Plan(pdir).project().resolve() if (pdir / "STATE.md").is_file() else pdir


def cmd_probe(config, args):
    shared = ledger.shared_dir(config)
    action = args.probe_action
    try:
        if action == "list":
            os_filter = "*" if args.all_os else sys.platform
            cards = kb.search_cards(shared, query="", topic=args.topic or "", current_os=os_filter,
                                    limit=500, bump_reuse=False)
            if not cards:
                print("no verified probes recorded yet")
                return 0
            for card in cards:
                print_probe_card(card, shared, show_snippet=False)
            return 0
        if action == "search":
            t0 = time.time()
            os_filter = "*" if args.all_os else (args.os or sys.platform)
            cards = kb.search_cards(shared, query=args.query or "", topic=args.topic or "",
                                    current_os=os_filter, limit=args.limit, bump_reuse=True)
            update_prep(config, args.plan, probe_sec=time.time() - t0, probes_reused=len(cards))
            if not cards:
                print("no matching verified probes")
                return 0
            for card in cards:
                print_probe_card(card, shared, show_snippet=args.show_snippet)
            return 0
        if action == "export":
            t0 = time.time()
            proj = (Path(args.project).resolve() if args.project
                    else (resolve_probe_project(args.plan) or Path.cwd().resolve()))
            if not proj.is_dir():
                raise SetupError(f"project folder not found: {proj}")
            dest = Path(args.dest)
            dest = dest.resolve() if dest.is_absolute() else (proj / dest).resolve()
            card, written = kb.export_snippet(shared, args.ref, dest, allowed_root=proj)
            update_prep(config, args.plan, probe_sec=time.time() - t0, probes_reused=1)
            print(f"EXPORTED [{card['topic']}/{card['key']}] -> {written}")
            return 0
        # action == "record"
        proj = resolve_probe_project(args.plan)
        cwd = Path(args.cwd).resolve() if args.cwd else (proj or Path.cwd().resolve())
        if not cwd.is_dir():
            raise SetupError(f"working folder not found: {cwd}")
        snippet_code, ext = None, args.ext or "py"
        if args.snippet_file:
            spath = Path(args.snippet_file)
            spath = spath.resolve() if spath.is_absolute() else (cwd / spath).resolve()
            if not spath.is_file():
                raise SetupError(f"snippet file not found: {spath}")
            snippet_code = spath.read_text(encoding="utf-8-sig")
            if not args.ext and spath.suffix:
                ext = spath.suffix.lstrip(".")
        t0 = time.time()
        code, out, err = run_process(shell_command(args.cmd, cwd), cwd, config["timeout_sec"]["check"])
        elapsed = time.time() - t0
        verified = (code != 0) if args.expect_fail else (code == 0)
        combined = ((out or "") + "\n" + (err or "")).strip()[-TAIL:]
        _, meta = prep_meta_folder(args.plan)
        if meta is not None:
            meta.mkdir(parents=True, exist_ok=True)
            local_row = {"at": kb.stamp(), "topic": args.topic, "key": args.key, "cmd": args.cmd,
                         "exit_code": code, "sec": round(elapsed, 2), "verified": verified, "output": combined}
            with (meta / "probes.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(local_row, ensure_ascii=False) + "\n")
        update_prep(config, args.plan, probe_sec=elapsed, probes_recorded=1 if verified else 0)
        if not verified:
            want = "non-zero (--expect-fail)" if args.expect_fail else "0"
            print(f"FAIL probe command exited {code} (expected {want}); not saved to shared KB")
            if combined:
                print(combined)
            return 1
        mgr = str(args.manager_model or os.environ.get("LOCAL_LLM_MANAGER_MODEL")
                  or config.get("manager_model") or "").strip()
        card = kb.upsert_card(
            shared, topic=args.topic, key=args.key, fact=args.fact, gotcha=args.gotcha or "",
            verify_cmd=args.cmd, tool_version=args.tool_version or "", target_os=args.os,
            verified=True, kind="gotcha" if args.expect_fail else "fact",
            snippet_code=snippet_code, ext=ext, project_root=proj or cwd, manager_model=mgr,
        )
        snip_note = f" snippet={card['snippet']}" if card.get("snippet") else ""
        print(f"SAVED [{card['topic']}/{card['key']}] os={card['os']} ({elapsed:.1f}s){snip_note}")
        return 0
    except ValueError as exc:
        raise SetupError(str(exc)) from exc


# ---------- lab ----------

def cmd_lab(config, args):
    """Try a workflow, measure it, compare changes and keep the winner. The rules are in lab.py."""
    action, limits = args.lab_action, config["lab"]
    try:
        if action == "new":
            folder = lab.create(args.project or Path.cwd(), args.name, args.goal)
            print(f"created {folder}\nNEXT write LAB.md, lab.json, measure.py, the samples and attempts/01_baseline. "
                  "Then: lab check")
            return 0
        room = lab.Lab(args.lab)
        if action == "add":
            print(f"created {lab.add(room, args.name, args.why, args.source)}\nNEXT change one thing in it. Then: lab run")
            return 0
        if action == "compare":
            print(lab.report(room, limits["max_rounds"]))
            return 0
        if action == "handover":
            return hand_over(config, args, room)
        runner = lab.Runner(room, run_process, tmp_dir(room.project, "lab"), config["timeout_sec"]["check"],
                            config["bench"]["max_copy_mb"])
        start = time.time()
        try:
            if action == "check":
                found = lab.check(room, runner)
                for ok, text in found:
                    print(f"{'PASS' if ok else 'FAIL'} {text}")
                return 0 if all(ok for ok, _ in found) else 1
            ready = [Path(folder).resolve() for folder in args.outputs or ()]
            if action == "run":
                row = lab.run_attempt(room, runner, args.attempt, limits["repeat"], limits["max_rounds"], ready)
                print(f"{'PASS' if row['passed'] else 'FAIL'} {row['attempt']}")
                for reason in row["reasons"]:
                    print(f"  {reason}")
                print(lab.report(room, limits["max_rounds"]))
                return 0 if row["passed"] else 1
            ok, text = lab.promote(room, runner, args.attempt, args.to, limits["repeat"], ledger.shared_dir(config),
                                   args.snippet, args.fact, args.gotcha, args.replace, ready)
            lab.report(room, limits["max_rounds"])
            print(f"{'PASS' if ok else 'FAIL'} {text}")
            return 0 if ok else 1
        finally:
            update_prep(config, None, probe_sec=time.time() - start)
    except ValueError as exc:  # LabError, and the errors of kb.py
        raise SetupError(str(exc)) from exc


def hand_over(config, args, room):
    """Rehearse a promoted tool with its check, then write, examine and seal a plan of one task."""
    folder = handover.plan_folder(room, args.dir, args.replace)  # first, because it costs nothing
    job = handover.Job(room, args.run, args.check, args.expect, args.reads, args.writes, args.goal)
    timeout, start = config["timeout_sec"]["check"], time.time()

    def shell(command, cwd):
        return run_process(shell_command(command, cwd), cwd, timeout)

    try:
        lines, seconds, others = handover.Rehearsal(job, shell, matches, tmp_dir(room.project, "lab"),
                                                    config["bench"]["max_copy_mb"], config["ignore_dirs"]).prove()
    finally:
        update_prep(config, None, probe_sec=time.time() - start)
    print("\n".join(lines), flush=True)
    tmp_dir(room.project, "private")  # creates the folder together with its .gitignore
    exam = handover.write_plan(job, folder, seconds, others)
    errors = handover.problems(folder, room.project)
    if errors:
        raise SetupError("the written plan has mistakes: " + "; ".join(errors))
    common = {"plan": str(folder), "model": args.model}
    if cmd_stress(config, argparse.Namespace(**common, exam=str(exam), final=True, quick=True, repeat=None)):
        print("FAIL the small model did not pass the exam, so the plan is not sealed. Read the wrong answers above. "
              "Run the same command once more, or make a normal plan")
        return 1
    if cmd_seal(config, argparse.Namespace(**common, project=str(room.project), untested=False,
                                           manager_model=args.manager_model)):
        return 1
    print(f"READY the plan is in {folder}. NEXT: /llm-worker, or work \"{folder}\" --all. For new data: repeat, then work")
    return 0


# ---------- bench ----------

def bench_copy(config, plan, source, overlay, target):
    """A clean project without the plan, plus the files that this variant prepares."""
    ignored = {name.casefold() for name in config["ignore_dirs"]}
    # Without the .tmp folder, because the copy is made inside it.
    # Without the labs, because they hold tuned values and answers.
    hidden = {os.path.normcase(str(path)) for path in [*plan_files(plan), Path(source).joinpath(*guard.KIT_TMP),
                                                       *lab.folders(source)]}

    def skip(folder, names):
        return [name for name in names if name.casefold() in ignored
                or os.path.normcase(os.path.join(folder, name)) in hidden]

    shutil.copytree(source, target, ignore=skip)
    if overlay.is_dir():
        shutil.copytree(overlay, target, dirs_exist_ok=True)


def isolate(root):
    """Make the copy its own git repository.

    OpenCode lets an agent edit everything inside the surrounding repository. Without this step the model could
    reach from the copy in .tmp/llm/bench into the real project.
    """
    git = shutil.which("git")
    if git:
        env = {key: value for key, value in os.environ.items() if key not in ("GIT_DIR", "GIT_WORK_TREE")}
        subprocess.run([git, "init", "-q", "--template=", str(root)], capture_output=True, check=False, env=env,
                       stdin=subprocess.DEVNULL, timeout=60)
    if not (root / ".git").exists() and any((parent / ".git").exists() for parent in root.parents):
        raise SetupError("bench needs git on PATH, because this project is a git repository")


def bench_run(config, model, plan, task, body, source, overlay, verify, name, bench):
    """Run one variant once in its own copy. Return (passed, work seconds, output tokens)."""
    with tempfile.TemporaryDirectory(prefix="b_", dir=tmp_dir(plan.project(), "bench"), ignore_cleanup_errors=True) as temp:
        root = Path(temp).resolve() / "project"
        bench_copy(config, plan, source, overlay, root)
        isolate(root)
        before = take_snapshot(config, plan, task, root)
        run = {"id": secrets.token_hex(4), "mode": "bench", "model": model, "start": time.time(),
               "model_sec": 0.0, "work_sec": 0.0, "in": 0, "out": 0, "said": "", "timing_ok": True}
        reply = call_model(config, model, "work", WORK_MESSAGE, root, plan.packet(task, body=body),
                           limit=time_limit(config, plan, task), label=name)
        add_reply(run, reply)
        if reply["error"] and not reply["out"] and not reply["timeout"]:
            raise SetupError(f"the model did not answer: {reply['error']}")
        changed, extra, _ = file_changes(config, plan, task, before, root)
        for rel in extra:
            stray = (root / rel).resolve()
            if stray.is_relative_to(root) and stray.is_file():
                stray.unlink(missing_ok=True)
        check = run_check(config, plan, task, root)
        sec = time.time() - run["start"]
        reason = "" if check["passed"] else check["output"][-300:]
        if reply["timeout"]:
            reason = "timeout"
        elif changed:
            reason = f"changed {', '.join(changed[:5])}"
        elif not reason and verify.is_file():
            code, out, err = run_process([sys.executable, "-X", "utf8", str(verify)], root,
                                         config["timeout_sec"]["check"])
            if code != 0:
                reason = f"verify.py: {(out + err).strip()[-300:]}"
        log_attempt(config, plan, task, run, 1, "plan", "fail" if reason else "pass",
                    {**check, "output": reason}, style=name, bench=bench, sec=round(sec, 1))
        print(f"{'FAIL' if reason else 'PASS'} {name:<10} work {reply['work_sec']:>4.0f}s  wait {sec - reply['work_sec']:>3.0f}s  in {reply['in']}  out {reply['out']}"
              + (f"  new files: {', '.join(extra[:5])}" if extra else "")
              + (f"\n  {reason}" if reason else ""), flush=True)
        return not reason, reply["work_sec"], reply["out"]


def cmd_bench(config, args):
    """Compare ways of writing one task. Quality first, then work time, confirmed by output tokens."""
    plan, task = Plan(args.plan), args.task
    plan.require(task)
    folder = Path(args.variants).resolve()
    variants = {path.stem: path.read_text(encoding="utf-8-sig") for path in sorted(folder.glob("*.md"))}
    if len(variants) < 2:
        raise SetupError(f"{folder} needs at least 2 variants, for example steps.md and skeleton.md")
    if not check_plan.task_info(plan.tasks[task])["allow"]:
        raise SetupError(f"{task} needs an allowed-files line, so bench can protect quality")
    for name, body in variants.items():
        if (list(check_plan.split_tasks(body)[1]) != [task]
                or check_plan.check_spec(body) != check_plan.check_spec(plan.tasks[task])):
            raise SetupError(f"{name}.md must hold only '## {task}' with the same check and expected value")
    source = Path(args.fixture).resolve() if args.fixture else plan.project().resolve()
    if not source.is_dir():
        raise SetupError(f"folder not found: {source}")
    size = sum(info[0] for info in guard.snapshot(source, config["ignore_dirs"], lab.folders(source)).values())
    if size > config["bench"]["max_copy_mb"] * 1_000_000:
        raise SetupError(f"{source} is {size / 1e6:.0f} MB. Use --fixture with a small sample")
    for name in variants:
        with tempfile.TemporaryDirectory(prefix="b_", dir=tmp_dir(plan.project(), "bench"), ignore_cleanup_errors=True) as temp:
            root = Path(temp).resolve() / "project"
            bench_copy(config, plan, source, folder / name, root)
            if run_check(config, plan, task, root)["passed"]:
                raise SetupError(f"{name}: the check passes before any work. Use --fixture with a clean start")
    model = pick_model(config, args.model)
    warm = call_model(config, model, "exam", PING, tempfile.gettempdir())
    if warm["error"]:
        raise SetupError(f"model is not ready: {warm['error']}")
    bench, runs = secrets.token_hex(4), args.runs or config["bench"]["runs"]
    screen = min(config["bench"]["screen_runs"], runs)
    times, words, failed = {name: [] for name in variants}, {name: [] for name in variants}, set()
    t0 = time.time()
    for turn in range(runs):
        order = [name for name in variants if name not in failed]
        if turn >= screen:  # only the two fastest are worth more model time
            order = sorted(order, key=lambda n: median(times[n][:screen]))[:2]
        random.Random(f"{bench}-{turn}").shuffle(order)  # spreads server load evenly
        for name in order:
            passed, sec, out = bench_run(config, model, plan, task, variants[name], source, folder / name,
                                    folder / "verify.py", name, bench)
            times[name].append(sec)
            words[name].append(out)
            if not passed:
                failed.add(name)
    update_prep(config, plan, verify_sec=time.time() - t0, exam_rounds=1)
    print("\nvariant     quality  work    fastest  slowest  tokens")
    ranking = sorted((name for name in variants if name not in failed), key=lambda n: median(times[n]))
    for name in [*ranking, *sorted(failed)]:
        good = len(times[name]) - (name in failed)
        print(f"{name:<11} {good}/{len(times[name])}      {median(times[name]):>4.0f}s"
              f"   {min(times[name]):>4.0f}s    {max(times[name]):>4.0f}s   {median(words[name]):>6.0f}{'  OUT' if name in failed else ''}")
    if not ranking:
        print("FAIL no variant passed every run")
        return 1
    best = median(times[ranking[0]])
    close = [name for name in ranking[1:] if median(times[name]) <= best * (1 + config["bench"]["tie_percent"] / 100)]
    # Tokens do not depend on the network, so a time advantage without them is probably luck.
    fewest = min(ranking, key=lambda n: median(words[n]))
    if fewest != ranking[0] and fewest not in close:
        print(f"INCONCLUSIVE {ranking[0]} was faster but {fewest} wrote less. Run bench again")
        return 0
    print(f"BEST {ranking[0]}" + (f" (too close to call against {', '.join(close)})" if close else ""))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, function, *positional, model=False, repeat=False):
        sub = commands.add_parser(name)
        sub.set_defaults(function=function)
        for item in positional:
            sub.add_argument(item)
        if model:
            sub.add_argument("--model", help="must match allowed_models in config.json")
        if repeat:
            sub.add_argument("--repeat", type=int, choices=range(1, 21), metavar="1-20")
        return sub

    add("doctor", cmd_doctor, model=True).add_argument("--offline", action="store_true")
    add("ping", cmd_ping, model=True)
    prep = commands.add_parser("prep")
    prep_sub = prep.add_subparsers(dest="prep_action", required=True)
    pstart = prep_sub.add_parser("start")
    pstart.set_defaults(function=cmd_prep)
    pstart.add_argument("plan", nargs="?")
    pstart.add_argument("--manager-model")
    pstart.add_argument("--stage", choices=("initial", "repair"))
    pstat = prep_sub.add_parser("status")
    pstat.set_defaults(function=cmd_prep)
    pstat.add_argument("plan", nargs="?")

    probe = commands.add_parser("probe")
    probe_sub = probe.add_subparsers(dest="probe_action", required=True)
    psearch = probe_sub.add_parser("search")
    psearch.set_defaults(function=cmd_probe)
    psearch.add_argument("query", nargs="?", default="")
    psearch.add_argument("--topic")
    psearch.add_argument("--limit", type=int, default=5)
    psearch.add_argument("--os")
    psearch.add_argument("--all-os", action="store_true")
    psearch.add_argument("--show-snippet", action="store_true")
    psearch.add_argument("--plan")

    plist = probe_sub.add_parser("list")
    plist.set_defaults(function=cmd_probe)
    plist.add_argument("--topic")
    plist.add_argument("--all-os", action="store_true")

    prec = probe_sub.add_parser("record")
    prec.set_defaults(function=cmd_probe)
    prec.add_argument("--topic", required=True)
    prec.add_argument("--key", required=True)
    prec.add_argument("--cmd", required=True)
    prec.add_argument("--fact", required=True)
    prec.add_argument("--gotcha")
    prec.add_argument("--version", dest="tool_version")
    prec.add_argument("--os")
    prec.add_argument("--snippet-file")
    prec.add_argument("--ext")
    prec.add_argument("--cwd")
    prec.add_argument("--plan")
    prec.add_argument("--manager-model")
    prec.add_argument("--expect-fail", action="store_true")

    pexp = probe_sub.add_parser("export")
    pexp.set_defaults(function=cmd_probe)
    pexp.add_argument("ref")
    pexp.add_argument("dest")
    pexp.add_argument("--plan")
    pexp.add_argument("--project")

    add("packet", cmd_packet, "plan", "task")
    add("exam", cmd_exam, "plan", "exam", model=True, repeat=True).add_argument("--task")
    stress = add("stress", cmd_stress, "plan", "exam", model=True, repeat=True)
    stress.add_argument("--final", action="store_true", help="also use the reserve bank; needed for seal")
    stress.add_argument("--quick", action="store_true", help="one round instead of stress_repeat")
    add("diet", cmd_diet, "plan", "exam", "task", model=True, repeat=True)
    seal = add("seal", cmd_seal, "plan")
    seal.add_argument("--project", help="folder where the work happens (default: plan folder)")
    seal.add_argument("--untested", action="store_true")
    seal.add_argument("--manager-model", help="override detected manager model name")
    add("status", cmd_status, "plan")
    add("next", cmd_next, "plan")
    add("done", cmd_done, "plan", "task").add_argument("--note")
    work = add("work", cmd_work, "plan", model=True)
    work.add_argument("task", nargs="?")
    work.add_argument("--all", action="store_true")
    add("repeat", cmd_repeat, "plan").add_argument(
        "--restart", action="store_true", help="also when the last run is not finished")
    add("unblock", cmd_unblock, "plan", "task").add_argument(
        "--approved", action="store_true", help="the user agreed to continue")
    add("idea", cmd_idea, "plan", "task", model=True).add_argument("--diagram", action="store_true")
    review = add("review", cmd_review, "plan", "task")
    review.add_argument("verdict", choices=("accept", "redo"))
    review.add_argument("--note")
    bench = add("bench", cmd_bench, "plan", "task", "variants", model=True)
    bench.add_argument("--fixture", help="clean project to copy (default: the plan's project)")
    bench.add_argument("--runs", type=int, choices=range(1, 21), metavar="1-20")
    add("report", cmd_report).add_argument("plan", nargs="?")
    add("learn", cmd_learn).add_argument("plan", nargs="?")

    mix_sub = commands.add_parser("mix").add_subparsers(dest="mix_action", required=True)
    for name in ("show", "check", "suggest"):
        sub = mix_sub.add_parser(name)
        sub.set_defaults(function=cmd_mix)
        sub.add_argument("plan", **({"nargs": "?"} if name == "show" else {}))
        sub.add_argument("--project", help="folder where the work happens, before the plan is sealed")
    mset = mix_sub.add_parser("set")
    mset.set_defaults(function=cmd_mix)
    mset.add_argument("value", help="auto, agentic, subagent or RUN:GUIDE:SOLVE, for example 35:55:10")
    mset.add_argument("--scope", choices=("user", "project", "plan"), required=True)
    mset.add_argument("--level", choices=tuple(mix.LEVELS), help="rules for your own share (default: agentic)")
    mset.add_argument("--dir", help="project or plan folder (default: current folder)")
    mset.add_argument("--reason", help="why this plan differs from the settings")

    config_sub = commands.add_parser("config").add_subparsers(dest="config_action", required=True)
    for name in ("list", "get", "set", "unset", "validate"):
        sub = config_sub.add_parser(name)
        sub.set_defaults(function=cmd_config)
        if name in ("get", "set", "unset"):
            sub.add_argument("key", help="for example time_limit.factor")
        if name == "set":
            sub.add_argument("value")
        sub.add_argument("--scope", choices=("user", "project"), required=name in ("set", "unset"))
        sub.add_argument("--dir", help="project folder (default: current folder)")

    lab_sub = commands.add_parser("lab").add_subparsers(dest="lab_action", required=True)
    for name, about in (("new", "create <project>/lab/NAME with templates"),
                        ("check", "prove that measure.py can tell good from bad"),
                        ("add", "start the next attempt as a copy of an earlier one"),
                        ("run", "run one attempt, measure it and compare"),
                        ("compare", "show the table again"),
                        ("promote", "test the winner on unseen samples and copy it to the project"),
                        ("handover", "rehearse a promoted tool, then write, examine and seal a plan of one task")):
        sub = lab_sub.add_parser(name, help=about, description=about)
        sub.set_defaults(function=cmd_lab)
        if name != "new":
            sub.add_argument("lab", help="<project>/lab/<name>")
        if name in ("new", "add"):
            sub.add_argument("name")
        if name in ("run", "promote"):
            sub.add_argument("attempt", help="the folder name or its number, for example 02")
            sub.add_argument("--outputs", nargs="+", metavar="DIR",
                             help="outputs made by hand, for example in a live editor. One folder per run, with a folder per case")
        if name == "new":
            sub.add_argument("--goal")
            sub.add_argument("--project", help="default: current folder")
        if name == "add":
            sub.add_argument("--why", required=True, help="what changes, and which number should get better")
            sub.add_argument("--from", dest="source", help="attempt to copy (default: the baseline)")
        if name == "promote":
            sub.add_argument("--to", required=True, help="file or folder in the project, for example tools/x.py")
            sub.add_argument("--snippet", metavar="TOPIC/KEY", help="also save it for other projects")
            sub.add_argument("--fact", help="what the snippet does and when to use it")
            sub.add_argument("--gotcha")
            sub.add_argument("--replace", action="store_true", help="the user agreed to overwrite")
        if name == "handover":
            sub.add_argument("--run", required=True, metavar="CMD", help="starts the promoted tool, from the project folder")
            sub.add_argument("--check", required=True, metavar="CMD",
                             help="works out the answer from the input in another way and compares it with the result")
            sub.add_argument("--expect", required=True, metavar="TEXT", help="the whole line that the check prints when all is right")
            sub.add_argument("--reads", required=True, nargs="+", metavar="PATH", help="input files and folders")
            sub.add_argument("--writes", required=True, nargs="+", metavar="PATH", help="result files and folders")
            sub.add_argument("--goal", help="one sentence (default: the goal of the lab)")
            sub.add_argument("--dir", help="folder for the plan (default: the project folder)")
            sub.add_argument("--replace", action="store_true", help="make the plan of an earlier handover again")
            sub.add_argument("--model")
            sub.add_argument("--manager-model")

    agents = add("agents", cmd_agents, "plan")
    agents.add_argument("--project", help="folder where the work happens, before the plan is sealed")
    agents.add_argument("--remove", action="store_true")
    return parser


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args()
    try:
        # `config` must work while a settings file is broken, because it is the way to repair it.
        return args.function({} if args.function is cmd_config else load_config(args), args)
    except Blocked as exc:
        print(f"BLOCKED {exc}")
        return 3
    except KeyError as exc:
        print(f"ERROR config.json or plan is missing {exc}")
        return 2
    except (SetupError, settings.SettingsError, OSError, UnicodeDecodeError, re.error) as exc:
        print(f"ERROR {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

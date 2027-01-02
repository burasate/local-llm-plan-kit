"""Try a workflow in <project>/lab/<name>, measure it, compare the changes and keep the winner as a tool.

Standard library only. The planner writes the attempts and measure.py. This script runs them on copies,
measures every run the same way and decides what is better, so that nobody has to trust a claim.

  lab.json           what to run, which limits must hold and which number should get better
  measure.py         prints one JSON object with the metrics of one output folder
  samples/<set>/     tune = for changing things, holdout = only for `promote`,
                     good and bad = finished outputs that prove that measure.py can tell them apart
  attempts/NN_name/  one idea each. 01_baseline is the workflow as the user does it today
  results.jsonl, RESULTS.md, outputs/   written by this script only
"""
import ast
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from statistics import median

import kb

NAME = re.compile(r"[a-z0-9][a-z0-9_]{0,47}")
ATTEMPT = re.compile(r"\d{2}_[a-z0-9][a-z0-9_]{0,47}")
CASE = re.compile(r"\w[\w.-]{0,63}")
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
BASELINE = "01_"
SETS = ("tune", "holdout", "good", "bad")
NOTE = "NOTE.md"
# Not part of the yardstick: changing these does not change how an attempt is measured.
NOT_YARDSTICK = {"attempts", "outputs", "results.jsonl", "results.md", "lab.md", "lab.json", ".ignore", ".gitignore"}
CLOSED = {"lab", ".tmp", ".local_llm", ".git"}  # folders that a promoted tool may not go to
STOP_AFTER = 2  # attempts in a row without a gain
TAIL = 600

SPEC_TEMPLATE = {
    "goal": "",
    "run": ["{python}", "{attempt}/run.py", "{input}", "{output}"],
    "measure": ["{python}", "{lab}/measure.py", "{case}", "{output}"],
    "gates": {"complete": {"equals": True}},
    "primary": {"name": "error", "better": "lower", "min_gain": 0},
}
RUN_TEMPLATE = '''"""01_baseline: the workflow as the user does it today. Usage: run.py <input folder> <output folder>"""
import sys
from pathlib import Path

source, output = Path(sys.argv[1]), Path(sys.argv[2])
raise SystemExit("write this attempt first")
'''
MEASURE_TEMPLATE = '''"""Measure one output folder. Usage: measure.py <case folder> <output folder>

Print one JSON object on the last line. Values are numbers, true/false or null (could not be measured).
Read the real output and never crash on a missing or broken file: report it as a metric instead.
The time of a run is added by the lab as "sec".
"""
import json
import sys
from pathlib import Path

case, output = Path(sys.argv[1]), Path(sys.argv[2])  # case holds input/ and, when there is an answer, expected/
raise SystemExit("write measure.py first")
print(json.dumps({"complete": False, "error": None}))
'''
LAB_TEMPLATE = """# LAB - {name}

## Goal

{goal}

## The workflow as the user does it

1. (input -> step -> output, with the tool, its version and the exact settings)

## What good looks like

- Must hold (gates):
- Should get better (primary):
- Cannot be measured, the user decides:

## What we learned

- (one line per attempt: what was tried, what the numbers said, why)
"""


class LabError(ValueError):
    """Wrong input, or a step that is not allowed yet."""


# ---------- files ----------

def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise LabError(f"cannot read {path}: {exc}") from exc


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, path)


def walk(root):
    """Every file below root as (relative posix path, path), sorted. Python caches are left out."""
    found = []
    for folder, names, files in os.walk(root):
        names[:] = [name for name in names if name != "__pycache__"]
        for name in files:
            path = Path(folder) / name
            found.append((path.relative_to(root).as_posix(), path))
    return sorted(found)


def digest(files):
    total = hashlib.sha256()
    for name, path in files:
        total.update(f"{name}\0{path.stat().st_size}\0".encode("utf-8"))
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1_048_576), b""):
                total.update(block)
    return total.hexdigest()


def copy_folder(source, target):
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))


def names_folder(files, *places):
    """Return the first file that holds the full path of one of these folders, however the slashes are written."""
    wanted = [place for place in (re.sub(r"[\\/]+", "/", str(path)).casefold() for path in places) if len(place) > 3]
    for name, path in files:
        text = re.sub(r"[\\/]+", "/", path.read_bytes().decode("utf-8", "ignore")).casefold()
        if any(place in text for place in wanted):
            return name
    return None


def last_lines(text):
    """The end of a long output, starting at a whole line."""
    text = text.strip()
    return text if len(text) <= TAIL else "...\n" + text[-TAIL:].split("\n", 1)[-1]


def folders(project):
    """The labs of a project. Other things that people keep in a folder named lab are left alone."""
    return [path.parent for path in sorted((Path(project) / "lab").glob("*/lab.json"))]


# ---------- lab.json ----------

def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def braces(names):
    return ", ".join("{" + name + "}" for name in names)


def check_spec(spec):
    """Raise LabError for the first mistake. Unknown keys are mistakes too, because they are usually typing errors."""
    if not isinstance(spec, dict) or set(spec) - set(SPEC_TEMPLATE) or set(SPEC_TEMPLATE) - set(spec):
        raise LabError(f"lab.json needs exactly these keys: {', '.join(SPEC_TEMPLATE)}")
    for key, known, needed in (("run", ("python", "attempt", "input", "output", "project"), ("attempt", "output")),
                               ("measure", ("python", "lab", "case", "output", "project"), ("case", "output"))):
        words = spec[key]
        if not isinstance(words, list) or not words or not all(isinstance(word, str) and word for word in words):
            raise LabError(f"lab.json: {key} must be a list of texts, one per word of the command")
        used = {name.strip("{}") for word in words for name in PLACEHOLDER.findall(word)}
        if used - set(known) or set(needed) - used:
            raise LabError(f"lab.json: {key} must use {braces(needed)} and may use {braces(known)}")
    gates, primary = spec["gates"], spec["primary"]
    if not isinstance(gates, dict) or not gates:
        raise LabError("lab.json: gates needs at least one limit that every run must meet")
    for name, rule in gates.items():
        if not isinstance(rule, dict) or not rule or set(rule) - {"equals", "min", "max"}:
            raise LabError(f"lab.json: gate {name} needs equals, min or max")
        if any(not is_number(rule[key]) for key in ("min", "max") if key in rule):
            raise LabError(f"lab.json: min and max of gate {name} must be numbers")
        if "equals" in rule and not isinstance(rule["equals"], (bool, int, float, str)):
            raise LabError(f"lab.json: equals of gate {name} must be one value")
    if not isinstance(primary, dict) or set(primary) - {"name", "better", "min_gain"} \
            or not isinstance(primary.get("name"), str) or not primary["name"].strip():
        raise LabError("lab.json: primary needs name and better, and may have min_gain")
    if primary.get("better") not in ("lower", "higher"):
        raise LabError("lab.json: better of primary must be lower or higher")
    if not is_number(primary.get("min_gain", 0)) or primary.get("min_gain", 0) < 0:
        raise LabError("lab.json: min_gain of primary must be 0 or more")


def gate_failures(gates, metrics, skip=()):
    """Return one text per limit that does not hold. A metric that is missing or null never passes."""
    failed = []
    for name, rule in gates.items():
        if name in skip:
            continue
        value = metrics.get(name)
        if value is None:
            failed.append(f"{name} was not measured")
            continue
        # In Python True == 1, but a yes/no metric must not pass as a number.
        if "equals" in rule and (isinstance(value, bool) != isinstance(rule["equals"], bool) or value != rule["equals"]):
            failed.append(f"{name} = {value}, must be {rule['equals']}")
        for key, wrong in (("min", lambda limit: value < limit), ("max", lambda limit: value > limit)):
            if key in rule and (not is_number(value) or wrong(rule[key])):
                failed.append(f"{name} = {value}, {key} is {rule[key]}")
    return failed


def parse_metrics(text):
    """Read the JSON object on the last line that measure.py printed."""
    lines = [line for line in text.splitlines() if line.strip()]
    try:
        metrics = json.loads(lines[-1]) if lines else None
    except ValueError:
        metrics = None
    if not isinstance(metrics, dict) or not metrics:
        raise LabError(f"measure.py must print one JSON object on its last line, not: {text.strip()[-200:]!r}")
    for name, value in metrics.items():
        if not (value is None or isinstance(value, (bool, str)) or is_number(value)):
            raise LabError(f"measure.py: {name} must be a number, true/false, a text or null, not {value!r}")
    if "sec" in metrics:
        raise LabError('measure.py must not report "sec". The lab measures the time itself')
    return metrics


# ---------- one lab ----------

class Lab:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        if not (self.folder / "lab.json").is_file():
            raise LabError(f"lab.json not found in {self.folder}")
        if self.folder.parent.name.casefold() != "lab":
            raise LabError(f"a lab must be in <project>/lab/<name>, not {self.folder}")
        self.project = self.folder.parents[1]
        self.name = self.folder.name
        self.spec = read_json(self.folder / "lab.json")
        check_spec(self.spec)
        self.primary = {"min_gain": 0, **self.spec["primary"]}

    def cases(self, group):
        """Return the case folders of one set. Each holds what this set needs."""
        root, part = self.folder / "samples" / group, "input" if group in ("tune", "holdout") else "output"
        found = sorted(path for path in root.iterdir() if path.is_dir()) if root.is_dir() else []
        for path in found:
            if not CASE.fullmatch(path.name):
                raise LabError(f"{path}: use letters, digits, '.', '-' and '_' in the name of a case")
            if not (path / part).is_dir() or part == "input" and not walk(path / part):
                raise LabError(f"{path} needs a folder {part}{' with files' if part == 'input' else ''}")
        return found

    def yardstick(self):
        """Hash everything that decides how an attempt is measured, except the holdout samples."""
        rules = json.dumps({key: self.spec[key] for key in ("run", "measure", "gates", "primary")}, sort_keys=True)
        files = [(name, path) for name, path in walk(self.folder)
                 if name.split("/")[0].casefold() not in NOT_YARDSTICK and not name.startswith("samples/holdout/")]
        return hashlib.sha256((rules + digest(files)).encode("utf-8")).hexdigest()

    def holdout(self):
        return digest(walk(self.folder / "samples" / "holdout"))

    def attempts(self):
        root = self.folder / "attempts"
        return sorted(path.name for path in root.iterdir() if path.is_dir() and ATTEMPT.fullmatch(path.name)) \
            if root.is_dir() else []

    def baseline(self):
        names = [name for name in self.attempts() if name.startswith(BASELINE)]
        if len(names) != 1:
            raise LabError(f"attempts/ needs exactly one baseline, a folder that starts with {BASELINE}")
        return names[0]

    def attempt(self, name):
        """Accept the full name or only the number."""
        found = [item for item in self.attempts() if name in (item, item[:2])]
        if len(found) != 1:
            raise LabError(f"attempt {name} not found. There are: {', '.join(self.attempts()) or 'none'}")
        return found[0]

    def code_files(self, attempt):
        return [(name, path) for name, path in walk(self.folder / "attempts" / attempt) if name != NOTE]

    def why(self, attempt):
        path = self.folder / "attempts" / attempt / NOTE
        return " ".join(path.read_text(encoding="utf-8-sig").split()) if path.is_file() else ""

    def rows(self):
        path, rows = self.folder / "results.jsonl", []
        for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def add_row(self, kind, **values):
        row = {"v": 1, "kind": kind, "at": datetime.now().astimezone().isoformat(timespec="seconds"), **values}
        with (self.folder / "results.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row


class Runner:
    """Runs attempts and measure.py in throw-away folders. `run` is (command, folder, seconds) -> (code, out, err)."""

    def __init__(self, lab, run, work, timeout, max_mb):
        self.lab, self.run, self.work, self.timeout, self.max_mb = lab, run, Path(work), timeout, max_mb

    def command(self, words, **places):
        out = []
        for word in words:
            if word == "{python}":
                out += [sys.executable, "-B", "-X", "utf8"]
                continue
            for name, value in {"python": sys.executable, "project": self.lab.project, **places}.items():
                word = word.replace(f"{{{name}}}", str(value))
            out.append(word)
        return [shutil.which(out[0]) or out[0], *out[1:]]

    def measure(self, case, output, folder):
        words = self.command(self.lab.spec["measure"], lab=self.lab.folder, case=case, output=output)
        code, out, err = self.run(words, folder, self.timeout)
        if code != 0:
            raise LabError(f"measure.py {'took too long' if code is None else f'ended with exit {code}'} on {case.name}: "
                           f"{last_lines(err or out)}\nA missing or broken output must be a metric, not a crash. "
                           "If a file of the case is missing, such as expected/, add it. Then run `lab check` again")
        return parse_metrics(out)

    def temp(self):
        return tempfile.TemporaryDirectory(prefix="l_", dir=self.work, ignore_cleanup_errors=True)

    def once(self, attempt, case, ready=None, keep=None):
        """Run one attempt on one case. Return (metrics with sec, reasons why it failed)."""
        size = sum(path.stat().st_size for _, path in walk(case / "input"))
        if size > self.max_mb * 1_000_000:
            raise LabError(f"{case} is {size / 1e6:.0f} MB. Use a smaller sample or raise bench.max_copy_mb")
        with self.temp() as temp:
            root = Path(temp).resolve()
            # The attempt works on copies, away from samples/, so it cannot damage them or read the answers by accident.
            copy_folder(self.lab.folder / "attempts" / attempt, root / "attempt")
            copy_folder(case / "input", root / "input")
            (root / "output").mkdir()
            timing = {}
            if ready is not None:
                copy_folder(ready / case.name, root / "output")
            else:
                words = self.command(self.lab.spec["run"], attempt=root / "attempt", input=root / "input",
                                     output=root / "output")
                start = time.perf_counter()
                code, out, err = self.run(words, root, self.timeout)
                timing = {"sec": round(time.perf_counter() - start, 3)}
                if code != 0:
                    reason = "took too long" if code is None else f"exit {code}: {last_lines(err or out)}"
                    return timing, [reason]
            metrics = {**self.measure(case, root / "output", root), **timing}
            if keep is not None:
                copy_folder(root / "output", keep / case.name)
        failed = gate_failures(self.lab.spec["gates"], metrics)
        if not failed and not is_number(metrics.get(self.lab.primary["name"])):
            failed = [f"{self.lab.primary['name']} is not a number"]
        return metrics, failed

    def series(self, attempt, group, repeat, ready=()):
        """Run an attempt on every case, several times. `ready` holds folders with outputs made by hand."""
        cases = self.lab.cases(group)
        if not cases:
            raise LabError(f"samples/{group} has no case")
        for folder in ready:
            missing = [case.name for case in cases if not (folder / case.name).is_dir()]
            if missing:
                raise LabError(f"{folder} has no folder for {', '.join(missing)}")
        name, turns, reasons = self.lab.primary["name"], [], []
        with self.temp() as temp:
            keep = Path(temp).resolve() / "keep"
            keep.mkdir()
            for turn in range(len(ready) or repeat):
                found = {}
                for case in cases:
                    metrics, failed = self.once(attempt, case, ready[turn] if ready else None, None if turn else keep)
                    found[case.name] = metrics
                    reasons += [f"{case.name}: {reason}" for reason in failed]
                turns.append(found)
                if reasons:
                    break  # one failure is enough, so more runs would only cost time
            target = self.lab.folder / "outputs" / f"{attempt}{'' if group == 'tune' else '_' + group}"
            if target.exists():
                shutil.rmtree(target)
            copy_folder(keep, target)

        def means(key):
            values = [[found[case.name].get(key) for case in cases] for found in turns]
            return [sum(row) / len(row) for row in values if all(is_number(value) for value in row)]

        scores, seconds = means(name), means("sec")
        whole = len(scores) == len(turns)
        return {"attempt": attempt, "set": group, "repeat": len(turns), "manual": bool(ready), "passed": not reasons,
                "reasons": reasons[:10], "score": median(scores) if whole else None,
                "noise": max(scores) - min(scores) if whole else None, "sec": median(seconds) if seconds else None,
                "cases": {case.name: {"metrics": turns[0][case.name],
                                      "values": [found[case.name].get(name) for found in turns]} for case in cases}}


# ---------- decisions ----------

def judge(primary, old, new):
    """1 = new is better, -1 = worse, 0 = the difference is not larger than the noise."""
    gain = (old["score"] - new["score"]) * (1 if primary["better"] == "lower" else -1)
    rounding = 1e-9 * max(abs(old["score"]), abs(new["score"]), 1)
    margin = max(old["noise"], new["noise"], primary["min_gain"], rounding)
    return 1 if gain > margin else -1 if gain < -margin else 0


def worse_cases(primary, old, new):
    """Cases that became worse, although the average may have improved."""
    found = []
    for name, entry in new["cases"].items():
        before = old["cases"].get(name, {}).get("values", [])
        if not before or not all(is_number(value) for value in [*before, *entry["values"]]):
            continue
        pair = [{"score": median(values), "noise": max(values) - min(values)} for values in (before, entry["values"])]
        if judge(primary, *pair) < 0:
            found.append(name)
    return found


def overview(lab):
    """Judge the latest run of every attempt that was measured with the present yardstick."""
    yard, rows, names = lab.yardstick(), lab.rows(), lab.attempts()
    runs = [row for row in rows if row["kind"] == "run" and row["set"] == "tune"]
    valid = [row for row in runs if row["yard"] == yard]
    latest = {row["attempt"]: row for row in valid}
    base = next((name for name in names if name.startswith(BASELINE)), None)
    best, seen, since = None, [], 0
    for name in names:
        row = latest.get(name)
        if row is None:
            old = any(item["attempt"] == name for item in runs)
            seen.append({"attempt": name, "row": None, "verdict": "measured with an older yardstick, run again" if old
                         else "not run yet"})
            continue
        entry = {"attempt": name, "row": row, "edited": digest(lab.code_files(name)) != row["code"], "worse": []}
        if not row["passed"]:
            entry["verdict"] = "FAIL"
        elif best is None:
            entry["verdict"] = "ok"
        else:
            entry["verdict"] = {1: "better", 0: "same", -1: "worse"}[judge(lab.primary, best, row)]
        if row["passed"] and name != base and latest.get(base, {}).get("passed"):
            entry["worse"] = worse_cases(lab.primary, latest[base], row)
        if entry["verdict"] in ("ok", "better"):
            best, since = row, 0
        elif best is not None:
            since += 1
        seen.append(entry)
    codes = {row["code"] for row in valid if row["attempt"] != base}
    return {"yard": yard, "best": best, "entries": seen, "rounds": len(codes), "codes": codes, "since": since,
            "latest": latest, "base": base, "yards": len({row["yard"] for row in runs})}


def number(value):
    return "-" if value is None else f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.4g}"


def table(lab, view):
    """The comparison as Markdown, for the terminal and for RESULTS.md."""
    name = lab.primary["name"]
    lines = [f"| attempt | gates | {name}, mean of the cases ({lab.primary['better']} is better) | noise | worst case | sec | result |",
             "|---|---|---|---|---|---|---|"]
    for entry in view["entries"]:
        row = entry["row"]
        if row is None:
            lines.append(f"| {entry['attempt']} | - | - | - | - | - | {entry['verdict']} |")
            continue
        medians = {case: median(data["values"]) for case, data in row["cases"].items()
                   if data["values"] and all(is_number(value) for value in data["values"])}
        pick = max if lab.primary["better"] == "lower" else min
        worst = pick(medians, key=medians.get) if len(set(medians.values())) > 1 else None
        result = entry["verdict"]
        if view["best"] is row:
            result = "**BEST**"
        if entry["worse"]:
            result += f"; below the baseline on {', '.join(entry['worse'])}"
        if entry["edited"]:
            result += "; code changed after this run"
        noise = "one run" if row["repeat"] < 2 and row["passed"] else number(row["noise"])
        lines.append(f"| {entry['attempt']} | {'pass' if row['passed'] else 'FAIL'} | {number(row['score'])} | {noise} | "
                     f"{f'{worst} {number(medians[worst])}' if worst else '-'} | "
                     f"{'by hand' if row['manual'] else number(row['sec'])} | {result} |")
    return "\n".join(lines)


def advice(lab, view, max_rounds):
    """What to do next, in one line."""
    if view["base"] not in view["latest"]:
        return f"NEXT run the baseline: lab run {lab.name} 01"
    if view["best"] is None:
        text = "no attempt meets every gate yet"
        if view["rounds"] >= max_rounds:
            return f"STOP {text} after {view['rounds']} rounds. Tell the user"
        scored = [row for row in view["latest"].values() if row["score"] is not None]
        pick = min if lab.primary["better"] == "lower" else max
        near = f" The closest is {pick(scored, key=lambda row: row['score'])['attempt']}." if scored else ""
        return f"NEXT {text}.{near} Read why it failed, then change one thing: lab add"
    if any(entry["row"] is view["best"] and entry["edited"] for entry in view["entries"]):
        return f"NEXT {view['best']['attempt']} was changed after its run. Run it again"
    if any(row["kind"] == "promote" and row["ok"] and (row["yard"], row["code"]) == (view["yard"], view["best"]["code"])
           for row in lab.rows()):
        return f"DONE {view['best']['attempt']} is promoted"
    if view["rounds"] >= max_rounds:
        return f"STOP all {max_rounds} rounds are used. Promote {view['best']['attempt']} or ask the user"
    if view["since"] >= STOP_AFTER:
        return f"STOP {view['since']} attempts in a row without a gain. Promote {view['best']['attempt']}"
    return f"NEXT change one thing, or promote {view['best']['attempt']}"


def report(lab, max_rounds):
    """Write RESULTS.md and return the text for the terminal."""
    view = overview(lab)
    step = advice(lab, view, max_rounds)
    body = table(lab, view)
    lines = [f"# RESULTS - {lab.name}", "", "Written by `lab`. Do not edit.", "", body, "",
             f"- Rounds used: {view['rounds']} of {max_rounds}", f"- {step}"]
    if view["yards"] > 1:
        lines.append(f"- The yardstick changed {view['yards'] - 1} time(s). Older results are not compared")
    notes = [f"- **{name}**: {lab.why(name)}" for name in lab.attempts() if lab.why(name)]
    lines += ["", "## Why each attempt was made", "", *notes] if notes else []
    failed = [(entry["attempt"], reason) for entry in view["entries"] if entry["row"] for reason in entry["row"]["reasons"]]
    if failed:
        lines += ["", "## Why attempts failed", "", *(f"- {name}: {' '.join(reason.split())}" for name, reason in failed)]
    kept = [row for row in lab.rows() if row["kind"] == "promote"]
    if kept:
        lines += ["", "## Promoted", ""]
        lines += [f"- {row['at'][:10]} {row['attempt']}: " + (f"passed the holdout samples -> {', '.join(row['to'])}"
                  if row["ok"] else f"refused, {' '.join('; '.join(row['reasons']).split())}") for row in kept]
    write_text(lab.folder / "RESULTS.md", "\n".join(lines) + "\n")
    return f"{body}\nrounds {view['rounds']} of {max_rounds}\n{step}"


# ---------- commands ----------

def create(project, name, goal):
    project = Path(project).resolve()
    if not project.is_dir():
        raise LabError(f"project folder not found: {project}")
    if not NAME.fullmatch(name):
        raise LabError(f"'{name}': use 1-48 lowercase letters, digits and '_'")
    folder = project / "lab" / name
    if folder.exists():
        raise LabError(f"{folder} exists already. Choose another name, or continue with it")
    if not folder.resolve().is_relative_to(project):
        raise LabError(f"{project / 'lab'} is a link that leaves the project")
    goal = " ".join(str(goal or "").split())
    for group in SETS:
        (folder / "samples" / group).mkdir(parents=True)
    write_text(folder / "LAB.md", LAB_TEMPLATE.replace("{name}", name).replace("{goal}", goal or "(write it here)"))
    write_text(folder / "measure.py", MEASURE_TEMPLATE)
    write_text(folder / "attempts" / "01_baseline" / "run.py", RUN_TEMPLATE)
    write_text(folder / ".gitignore", "outputs/\n")
    # Search tools skip this folder, so the small model does not find tuned values and answers by accident.
    write_text(folder / ".ignore", "*\n")
    # Last, because this file makes it a lab.
    write_text(folder / "lab.json", json.dumps({**SPEC_TEMPLATE, "goal": goal}, ensure_ascii=False, indent=2) + "\n")
    return folder


def add(lab, name, why, source=None):
    """Start the next attempt as a copy of an earlier one, so that only the idea differs."""
    if not NAME.fullmatch(name):
        raise LabError(f"'{name}': use 1-48 lowercase letters, digits and '_'")
    why = " ".join(str(why or "").split())
    if not why:
        raise LabError("--why needs the idea: what changes, and which number should get better because of it")
    last = lab.attempts()[-1:] or [BASELINE]
    step = int(last[0][:2]) + 1
    if step > 99:
        raise LabError("there are 99 attempts already. Start a new lab")
    origin = lab.attempt(source) if source else lab.baseline()
    target = lab.folder / "attempts" / f"{step:02d}_{name}"
    copy_folder(lab.folder / "attempts" / origin, target)
    write_text(target / NOTE, f"{why} (from {origin})\n")
    return target


def check(lab, runner):
    """Prove that measure.py can be trusted. Return [(ok, text)] and remember the result."""
    found = []

    def say(ok, text):
        found.append((bool(ok), text))

    sets = {group: lab.cases(group) for group in SETS}
    for group in SETS:
        say(sets[group], f"samples/{group} has {len(sets[group])} case(s)")
    if not all(ok for ok, _ in found):
        return found

    def content(case):  # without the names, so a renamed copy is still a copy
        return tuple(sorted(digest([("", path)]) for _, path in walk(case / "input")))

    tune = {content(case) for case in sets["tune"]}
    copies = [case.name for case in sets["holdout"] if content(case) in tune]
    answers = {case: (case / "expected").is_dir() for cases in sets.values() for case in cases}
    if any(answers.values()):
        without = [case.name for case, has in answers.items() if not has]
        say(not without, "every case has expected/" + (f", but not {', '.join(without)}" if without else ""))
    say(not copies, "holdout uses other data than tune" + (f", but these are the same: {', '.join(copies)}" if copies else ""))
    gates, name, before = lab.spec["gates"], lab.primary["name"], lab.yardstick()
    with runner.temp() as temp:
        root = Path(temp).resolve()
        for case in sets["good"]:
            first = runner.measure(case, case / "output", root)
            failed = gate_failures(gates, first, skip=("sec",))
            say(not failed, f"good {case.name} passes" + (f", but {'; '.join(failed)}" if failed else ""))
            if name != "sec":
                say(is_number(first.get(name)), f"good {case.name} has a number for {name}")
            say(runner.measure(case, case / "output", root) == first, f"good {case.name} gives the same numbers twice")
        for case in sets["bad"]:
            failed = gate_failures(gates, runner.measure(case, case / "output", root), skip=("sec",))
            say(failed, f"bad {case.name} fails" + (f" ({'; '.join(failed)})" if failed else ", but it passes"))
        (root / "empty").mkdir()
        failed = gate_failures(gates, runner.measure(sets["tune"][0], root / "empty", root), skip=("sec",))
        say(failed, "an empty output fails" + ("" if failed else ", but it passes"))
    say(lab.yardstick() == before, "measure.py does not change the samples")
    lab.add_row("check", yard=before, holdout=lab.holdout(), ok=all(ok for ok, _ in found),
                failed=[text for ok, text in found if not ok])
    return found


def require_check(lab, yard, holdout=None):
    rows = [row for row in lab.rows() if row["kind"] == "check" and row["yard"] == yard
            and (holdout is None or row["holdout"] == holdout)]
    if not rows or not rows[-1]["ok"]:
        raise LabError("run `lab check` first: measure.py, lab.json or the samples are new or did not pass")


def run_attempt(lab, runner, name, repeat, max_rounds, ready=()):
    """Measure one attempt on the tune samples."""
    name = lab.attempt(name)
    view = overview(lab)
    require_check(lab, view["yard"])
    base, code = lab.baseline(), digest(lab.code_files(name))
    if ready and lab.primary["name"] == "sec":
        raise LabError("outputs made by hand have no time, so 'sec' cannot be the primary number")
    if names_folder(lab.code_files(name), lab.folder):
        raise LabError(f"{names_folder(lab.code_files(name), lab.folder)} of {name} holds the path of this lab, where the "
                       "answers are. Use the input and output folders that it gets as arguments")
    if name != base:
        if base not in view["latest"]:
            raise LabError(f"run the baseline first: lab run {lab.name} 01")
        if not lab.why(name):
            raise LabError(f"{name}/{NOTE} is missing. Write what changes and why, or use `lab add`")
        twins = [other for other in lab.attempts() if other != name and digest(lab.code_files(other)) == code]
        if twins:
            raise LabError(f"{name} has the same files as {twins[0]}. Make the change first")
        if code not in view["codes"] and view["rounds"] >= max_rounds:
            raise LabError(f"all {max_rounds} rounds are used. Promote the best attempt, or ask the user for more "
                           "(setting lab.max_rounds)")
    result = runner.series(name, "tune", repeat, ready)
    if lab.yardstick() != view["yard"]:
        raise LabError(f"{name} changed measure.py or the samples while it ran. Nothing was recorded. Restore them")
    return lab.add_row("run", yard=view["yard"], code=code, why=lab.why(name), **result)


def destination(lab, text, replace):
    path = Path(text)
    path = (path if path.is_absolute() else lab.project / path).resolve()
    if not path.is_relative_to(lab.project) or path == lab.project:
        raise LabError(f"{path} is outside the project {lab.project}")
    if path.relative_to(lab.project).parts[0].casefold() in CLOSED:
        raise LabError(f"{path}: choose a folder such as tools/")
    if path.exists() and not replace:
        raise LabError(f"{path} exists already. Choose another name, or use --replace when the user agreed")
    return path


def prepare_snippet(lab, shared, ref, fact, source, replace):
    """Check everything about the shared snippet before any work is done."""
    parts = str(ref).replace("\\", "/").split("/")
    if len(parts) != 2:
        raise LabError("--snippet must be TOPIC/KEY")
    if not str(fact or "").strip():
        raise LabError("--snippet needs --fact: one sentence about what the tool does and when to use it")
    topic, key = kb.normalize_slug(parts[0], "topic"), kb.normalize_slug(parts[1], "key")
    try:
        code = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LabError(f"{source.name} is not a text file, so it cannot be a snippet") from exc
    if source.suffix == ".py":
        try:
            ast.parse(code)
        except SyntaxError as exc:
            raise LabError(f"{source.name} has a syntax error: {exc}") from exc
    kb.sanitize_text(code)  # refuses a password or a token
    taken = any((card["topic"], card["key"]) == (topic, key) for card in kb.load_cards(shared))
    if taken and not replace:
        raise LabError(f"snippet {topic}/{key} exists already. Choose another key, or use --replace when the user agreed")
    return {"topic": topic, "key": key, "fact": fact, "snippet_code": code, "ext": source.suffix.lstrip(".") or "txt"}


def promote(lab, runner, name, to, repeat, shared=None, snippet=None, fact=None, gotcha="", replace=False, ready=()):
    """Test the winner on samples that were never used for tuning, then copy it to the project. Return (ok, text)."""
    name = lab.attempt(name)
    target, files = destination(lab, to, replace), lab.code_files(name)
    if not files:
        raise LabError(f"{name} holds no files")
    single = bool(target.suffix)
    if (single or snippet) and len(files) != 1:
        raise LabError(f"{name} has {len(files)} files. Use a folder for --to, such as tools/{lab.name}"
                       + (", and no --snippet" if snippet else ""))
    if single and target.is_dir() or not single and target.is_file():
        raise LabError(f"{target} is a {'folder' if single else 'file'}")
    private = names_folder(files, lab.project, Path.home())
    if private:
        raise LabError(f"{private} holds a path of this computer. Make it an argument, then run the attempt again")
    card = prepare_snippet(lab, shared, snippet, fact, files[0][1], replace) if snippet else None
    view, holdout, code = overview(lab), lab.holdout(), digest(files)
    require_check(lab, view["yard"], holdout)
    row = view["latest"].get(name)
    if row is None or row["code"] != code:
        raise LabError(f"{name} is new or changed. Run it on the tune samples first")
    if not row["passed"] or judge(lab.primary, view["best"], row) < 0:
        raise LabError(f"{name} is not the best attempt. Promote {view['best']['attempt']}" if view["best"]
                       else f"{name} does not meet every gate: {'; '.join(row['reasons'])}")
    before = [item for item in lab.rows() if item["kind"] == "promote" and item["holdout"] == holdout]
    if any(not item["ok"] for item in before):
        raise LabError("these holdout samples refused an attempt before, so they are no longer unseen. "
                       "Replace samples/holdout with new data and run `lab check`")
    known = [item for item in before if item["yard"] == view["yard"] and item["code"] == code]
    text = "holdout: passed before with the same files"
    if not known:
        result = runner.series(name, "holdout", repeat, ready)
        reasons = list(result["reasons"])
        text = f"holdout: {lab.primary['name']} {number(result['score'])}"
        if result["passed"] and name != view["base"] and not ready:
            old = runner.series(view["base"], "holdout", repeat)
            text += f", baseline {number(old['score']) if old['passed'] else 'FAIL'}"
            if old["passed"] and judge(lab.primary, old, result) < 0:
                reasons.append(f"worse than the baseline on the holdout samples ({number(result['score'])} "
                               f"against {number(old['score'])})")
        if (lab.yardstick(), lab.holdout()) != (view["yard"], holdout):
            raise LabError(f"{name} changed measure.py or the samples while it ran. Nothing was recorded. Restore them")
        if reasons:
            lab.add_row("promote", attempt=name, yard=view["yard"], holdout=holdout, code=code, ok=False,
                        reasons=reasons[:10], to=[])
            return False, text + "\n" + "\n".join(f"  {reason}" for reason in reasons[:10])
    if single:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(files[0][1], target)
    else:
        for rel, path in files:
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / rel)
    places = [target.relative_to(lab.project).as_posix()]
    if card:
        saved = kb.upsert_card(shared, **card, gotcha=gotcha or "", verify_cmd=f"lab promote {lab.name} {name}",
                               project_root=lab.project)
        places.append(f"snippet {saved['topic']}/{saved['key']}")
    lab.add_row("promote", attempt=name, yard=view["yard"], holdout=holdout, code=code, ok=True, reasons=[], to=places)
    if row is not view["best"]:
        text += f"\nNOTE {view['best']['attempt']} measured best. {name} is as good within the noise"
    return True, text + f"\nsaved {', '.join(places)}"

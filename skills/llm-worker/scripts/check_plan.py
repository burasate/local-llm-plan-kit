"""Check a STATE.md plan folder. Read-only, standard library only.

Usage: python -X utf8 check_plan.py <folder containing STATE.md> [<project folder>]
Exit code: 0 = no ERROR, 1 = at least one ERROR, 2 = wrong usage.
"""
import ast
import fnmatch
import json
import re
import sys
from pathlib import Path

import creative
import mix

ROW = re.compile(r"^\|\s*\[([ x~?!])\]\s*\|\s*(P\d+\.\d+)\s*\|", re.M)
HEAD = re.compile(r"^## (P\d+\.\d+)\b", re.M)
FENCE = re.compile(r"^[ \t]*```(\w*)[^\n]*\n(.*?)^[ \t]*```", re.M | re.S)
VAGUE = ["เหมาะสม", "ตามสมควร", "ถ้าจำเป็น", "ปรับให้ดี", "ลองดู", "etc.", "appropriate", "as needed"]
LIMITS = {"STATE.md": 7000, "CONTEXT.md": 7000}
STEP_LIMIT = 12000
CHECK = re.compile(r"^(?:ตรวจ|Check):[ \t]*\n+[ \t]*```\w*[^\n]*\n(.*?)^[ \t]*```", re.M | re.S)
PREFLIGHT = re.compile(r"^(?:เช็กก่อน|Preflight):[ \t]*\n+[ \t]*```\w*[^\n]*\n(.*?)^[ \t]*```[^\n]*\n?", re.M | re.S)
EXPECTED = re.compile(r"^(?:ต้องได้|Expected):[ \t]*`([^`\n]+)`", re.M)
RANGE = re.compile(r"(-?\d+(?:\.\d+)?)\.\.(-?\d+(?:\.\d+)?)")
SHALLOW_CHECK = re.compile(
    r"\b(?:os\.path\.(?:exists|isfile|isdir|getsize)|Path\([^)]*\)\.(?:exists|is_file|is_dir|stat)|Test-Path|Get-Item)\b")
DEEP_CHECK = re.compile(
    r"\b(?:open|read_text|read_bytes|json\.load|json\.loads|csv\.|probe|ffprobe|VideoCapture|cv2\.|Image\.open|"
    r"ast\.|re\.search|re\.match|sqlite3|ElementTree)\b|\S+\.py\b")
MEDIA_EXT = re.compile(r"\.(?:mp4|mov|avi|mkv|webm|wav|mp3|flac)\b", re.I)
MEDIA_PROBE = re.compile(r"\b(?:probe|ffprobe|ffmpeg|VideoCapture|cv2|av\.open|moviepy|wave\.open)\b|\S+\.py\b", re.I)
TOOL_REF = re.compile(r"(?:tools|checks)[/\\][A-Za-z0-9_./\\-]+\.py")
TODO_MARK = re.compile(r"\b(?:TODO|FIXME|NotImplementedError)\b")

KIND = re.compile(r"^(?:ชนิด|Kind):[ \t]*([a-z][\w-]*)[ \t]*$", re.M)
STYLE = re.compile(r"^(?:รูปแบบ|Style):[ \t]*([a-z][\w-]*)[ \t]*$", re.M)
ESTIMATE = re.compile(r"^(?:เวลาคาด|Estimate):[ \t]*(\d+)", re.M)
SESSION = re.compile(r"^(?:เซสชัน|Session|session):[ \t]*([^\n]+?)[ \t]*$", re.M)
SESSION_KEY = re.compile(r"^[A-Za-z0-9._-]+$")
REWIND = re.compile(r"^(?:ย้อนกลับเมื่อพลาด|on_fail_rewind):[ \t]*(P\d+\.\d+)[ \t]*$", re.M)
ALLOW = re.compile(r"^(?:แก้ไขได้|May change):(.*)$", re.M)
RISK = re.compile(r"^(?:ความเสี่ยง|Risk):[ \t]*(\S+)[ \t]*$", re.M)
GOAL = re.compile(r"^(?:เป้าหมาย|Goal):[ \t]*\S", re.M)
OPTIONS = re.compile(r"^(?:ทางเลือก|Options):[^\n]*\n+((?:[ \t]*(?:[-*]|\d+\.)[ \t]+[^\n]*\n?)+)", re.M)
PARAM_DIR = "tools/params/"
PARAM_RANGE = re.compile(r"(?:range|ช่วง):\s*(-?\d+(?:\.\d+)?)\.\.(-?\d+(?:\.\d+)?)")
PARAM_CHOICES = re.compile(r"(?:choices|ตัวเลือก):\s*([^|\n]+)")
PARAM_HINT = re.compile(r"(?:hint|คำใบ้):\s*\S")
MIN_HINTS = 2  # one question that points at the problem, then one narrower range
# Lines for the planner and the ledger. The model never sees them.
META = re.compile(r"^(?:ชนิด|Kind|รูปแบบ|Style|เวลาคาด|Estimate|เซสชัน|Session|session|ย้อนกลับเมื่อพลาด|on_fail_rewind|ความเสี่ยง|Risk):[^\n]*\n", re.M)


def order(task):
    return tuple(int(n) for n in task[1:].split("."))


def split_tasks(body):
    """Return (text before the first task, {task id: task section})."""
    found = list(HEAD.finditer(body))
    ends = [match.start() for match in found[1:]] + [len(body)]
    intro = body[:found[0].start()] if found else body
    return intro, {m.group(1): body[m.start():end] for m, end in zip(found, ends)}


def check_spec(section):
    """Return the check command and the expected value that local_llm.py uses."""
    command, expected = CHECK.search(section), EXPECTED.search(section)
    return (command.group(1).strip() if command else "",
            expected.group(1).strip() if expected else "")


def duplicates(items):
    return sorted({i for i in items if items.count(i) > 1}, key=order)


def parse_session(raw):
    """Return (session_key or None for fresh, error message or '')."""
    if not raw or raw.strip().lower() == "fresh":
        return None, ""
    parts = raw.strip().split()
    if len(parts) == 2 and parts[0].lower() == "continue" and SESSION_KEY.fullmatch(parts[1]):
        return parts[1], ""
    return None, "session must be 'fresh' or 'continue <key>' (letters, digits, '.', '_', '-')"


def task_info(section):
    """Return the kind, style, estimated seconds, session key, rewind target and allowed files of a task."""
    kind, style, estimate, session, rewind, allow = (p.search(section) for p in (KIND, STYLE, ESTIMATE, SESSION, REWIND, ALLOW))
    key, _ = parse_session(session.group(1) if session else "")
    risk = RISK.search(section)
    return {"kind": kind.group(1) if kind else "other", "style": style.group(1) if style else "steps",
            "risk": risk.group(1).lower() if risk else "",
            "estimate": int(estimate.group(1)) if estimate else None,
            "session": key,
            "rewind": rewind.group(1) if rewind else None,
            "allow": re.findall(r"`([^`]+)`", allow.group(1)) if allow else []}


def deliverable_patterns(info):
    """Non-helper output patterns declared in May change (excludes tools/ and checks/)."""
    raw = [p.replace("\\", "/").strip("/") for p in info["allow"] if p.strip()]
    return [p for p in raw if not p.casefold().startswith(("tools/", "checks/"))]


def can_overwrite(check_patterns, producer_patterns):
    """Return check May-change patterns that could modify a producer task's deliverables."""
    overlaps = []
    for cp in (p.replace("\\", "/").strip("/").casefold() for p in check_patterns if p.strip()):
        if cp.startswith(("tools/", "checks/")):
            continue
        for pp in (p.replace("\\", "/").strip("/").casefold() for p in producer_patterns if p.strip()):
            if fnmatch.fnmatchcase(pp, cp) or fnmatch.fnmatchcase(cp, pp):
                overlaps.append(cp)
                break
    return sorted(set(overlaps))


# ---------- tasks where the model decides ----------

def param_files(info):
    """Parameter files that a task may fill in. Patterns with a wildcard are not accepted as one."""
    raw = [p.replace("\\", "/").strip("/") for p in info["allow"]]
    return [p for p in raw if p.casefold().startswith(PARAM_DIR) and p.endswith(".py") and not re.search(r"[*?\[]", p)]


def read_params(source):
    """Return {NAME: {value, min, max, choices, hint}} of a parameter file. Nothing is executed.

    Each parameter is an upper-case name with a comment on the line above:
        # unit: px | range: 5..60 | hint: compare the noise of frames 1 and 12
        MIN_DISTANCE = None
    """
    lines, out = source.splitlines(), {}
    for node in ast.parse(source).body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id.isupper()):
            continue
        number, notes = node.lineno - 2, []
        while number >= 0 and lines[number].lstrip().startswith("#"):
            notes.insert(0, lines[number].lstrip("# \t"))
            number -= 1
        note = " | ".join(notes)
        span, choices = PARAM_RANGE.search(note), PARAM_CHOICES.search(note)
        try:
            value, constant = ast.literal_eval(node.value), True
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            value, constant = None, False
        out[node.targets[0].id] = {
            "value": value, "constant": constant,
            "min": float(span.group(1)) if span else None, "max": float(span.group(2)) if span else None,
            "choices": [item.strip().strip("'\"`") for item in choices.group(1).split(",") if item.strip()] if choices else [],
            "hint": bool(PARAM_HINT.search(note))}
    return out


def param_limits(source):
    """The part of a parameter file that the model may not change, in a form that fits in JSON."""
    return {name: {key: item[key] for key in ("min", "max", "choices")}
            for name, item in read_params(source).items() if item["min"] is not None or item["choices"]}


def params_outside(source, limits):
    """Mistakes in a filled parameter file, compared with the limits that were sealed."""
    try:
        found = read_params(source)
    except (SyntaxError, ValueError) as exc:
        return [f"not valid Python: {exc}"]
    out = []
    for name, limit in limits.items():
        item = found.get(name)
        if item is None:
            out.append(f"{name} is missing")
        elif not item["constant"]:
            out.append(f"{name} must be a plain value, not a calculation")
        elif item["value"] is None:
            out.append(f"{name} is still None. Choose a value")
        elif limit["choices"]:
            if str(item["value"]) not in limit["choices"]:
                out.append(f"{name} = {item['value']!r} is not one of {', '.join(limit['choices'])}")
        elif isinstance(item["value"], bool) or not isinstance(item["value"], (int, float)):
            out.append(f"{name} = {item['value']!r} must be a number")
        elif not limit["min"] <= item["value"] <= limit["max"]:
            out.append(f"{name} = {item['value']} is outside {limit['min']:g}..{limit['max']:g}")
    return out


def decision_problems(task, info, section, project_root, project_known, hints, started, written_earlier):
    """Return (errors, warnings) for the styles where the model decides something."""
    errors, warns = [], []
    if info["risk"] == "irreversible" and info["style"] != "script":
        errors.append(f"{task}: an irreversible task needs style 'script' with a tested script")
    if info["style"] not in mix.STYLE_TIER:
        warns.append(f"{task}: unknown style '{info['style']}', use one of {', '.join(mix.STYLE_TIER)}")
    if info["style"] not in ("params", "solve"):
        return errors, warns
    if len(hints) < MIN_HINTS:
        errors.append(f"{task}: style '{info['style']}' needs at least {MIN_HINTS} 'hints' in playbook.json, "
                      "first a question, then a narrower range")
    if info["style"] == "solve":
        options = OPTIONS.search(section)
        if not GOAL.search(section):
            errors.append(f"{task}: style 'solve' needs a 'Goal:' / 'เป้าหมาย:' line")
        if not options or len(options.group(1).strip().splitlines()) < 2:
            errors.append(f"{task}: style 'solve' needs at least 2 items under 'Options:' / 'ทางเลือก:'")
        return errors, warns
    files = param_files(info)
    if not files:
        errors.append(f"{task}: style 'params' needs one file like `{PARAM_DIR}p1_1.py` in May change")
    logic = [p for p in info["allow"] if p.replace("\\", "/").casefold().startswith("tools/") and
             p.replace("\\", "/").strip("/") not in files]
    if logic:
        errors.append(f"{task}: style 'params' may not change the logic ({', '.join(logic)}), only {PARAM_DIR}")
    for name in files:
        path = project_root / name
        if not path.is_file():
            if not written_earlier(name):
                (errors if project_known else warns).append(
                    f"{task}: parameter file {name} does not exist" + ("" if project_known else " here. Give the project folder"))
            continue
        try:
            params = read_params(path.read_text(encoding="utf-8-sig"))
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{name}: cannot read the parameters: {exc}")
            continue
        if not params:
            errors.append(f"{name}: no parameter like 'MIN_DISTANCE = None'")
        for key, item in params.items():
            if item["min"] is None and not item["choices"]:
                errors.append(f"{name}: {key} needs a comment above it with 'range: a..b' or 'choices: a, b'")
            elif item["min"] is not None and item["min"] >= item["max"]:
                errors.append(f"{name}: {key} has an empty range")
            if not item["hint"]:
                warns.append(f"{name}: {key} has no 'hint:' in its comment")
            if item["value"] is not None and not started:
                warns.append(f"{name}: {key} already holds an answer. Start with None so that the model decides")
            if re.search(rf"\b{re.escape(key)}\b`?\s*(?:=|:|คือ|is)\s*`?-?\d", "\n".join([section, *hints])):
                warns.append(f"{task}: the text gives away the value of {key}")
    return errors, warns


def playbook_problems(data, tasks):
    if not isinstance(data, dict) or not isinstance(data.get("tasks", {}), dict):
        return ["must be an object with 'tasks' and 'common'"]
    out, groups = [], [("common", data.get("common", []))]
    for task, entry in data.get("tasks", {}).items():
        if task not in tasks:
            out.append(f"{task} is not in the plan")
        if not isinstance(entry, dict) or not isinstance(entry.get("fallback", ""), str):
            out.append(f"{task}: needs 'fixes' (list) and 'fallback' (text)")
            continue
        if not isinstance(entry.get("hints", []), list) or not all(
                isinstance(hint, str) and hint.strip() for hint in entry.get("hints", [])):
            out.append(f"{task}: 'hints' must be a list of texts")
        groups.append((task, entry.get("fixes", [])))
    for name, fixes in groups:
        if not isinstance(fixes, list):
            out.append(f"{name}: fixes must be a list")
            continue
        for fix in fixes:
            if not isinstance(fix, dict) or not all(
                    isinstance(fix.get(key), str) and fix[key].strip() for key in ("when", "check", "fix")):
                out.append(f"{name}: every fix needs text in 'when', 'check' and 'fix'")
                continue
            try:
                re.compile(fix["when"])
            except re.error as exc:
                out.append(f"{name}: pattern {fix['when']!r}: {exc}")
    return out


def task_hints(book, task):
    """The hints of a task, or an empty list when the playbook is missing or malformed."""
    tasks = book.get("tasks") if isinstance(book, dict) else None
    entry = tasks.get(task) if isinstance(tasks, dict) else None
    hints = entry.get("hints") if isinstance(entry, dict) else None
    return [hint for hint in hints if isinstance(hint, str) and hint.strip()] if isinstance(hints, list) else []


def load(path, errors):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        errors.append(f"{path.name}: {exc}")
        return None


def check(folder, project=None):
    folder = Path(folder).resolve()
    lock_file = folder / ".local_llm" / "plan.lock.json"
    locked_proj = None
    if project is None and lock_file.is_file():
        try:
            locked_proj = json.loads(lock_file.read_text(encoding="utf-8-sig")).get("project")
        except (OSError, ValueError):
            locked_proj = None
    project_root = Path(project or locked_proj or folder).resolve()
    has_project_tools = project is not None or (project_root / "tools").is_dir() or (project_root / "checks").is_dir()

    errors, warns = [], []
    steps = sorted((folder / "steps").glob("P*.md"))
    paths = [folder / "STATE.md", folder / "CONTEXT.md", *steps]
    text = {}
    for path in paths:
        if path.is_file():
            text[path] = path.read_text(encoding="utf-8")
        else:
            errors.append(f"{path.name}: file is missing")
    if not steps:
        errors.append("steps/: no P<n>.md files")

    state = text.get(folder / "STATE.md", "")
    rows = [task for _, task in ROW.findall(state)]
    marks = {task: mark for mark, task in ROW.findall(state)}
    try:
        mix.parse_header(state)
    except ValueError as exc:
        errors.append(f"STATE.md: LEVEL: {exc}")
    book = {}
    if (folder / "playbook.json").is_file():
        book = load(folder / "playbook.json", errors)
    if not rows:
        errors.append("STATE.md: no task rows like '| [ ] | P0.1 | ...'")
    if rows != sorted(rows, key=order):
        errors.append("STATE.md: tasks are not in order")

    heads = []
    infos = {}
    session_uses = {}
    phase_kinds = {}
    rewinds = []
    parsed_scripts = {}
    for path in steps:
        body = text[path]
        found = list(HEAD.finditer(body))
        for i, match in enumerate(found):
            task = match.group(1)
            earlier = list(heads)
            heads.append(task)
            if not task.startswith(path.stem + "."):
                errors.append(f"{path.name}: {task} belongs in another file")
            end = found[i + 1].start() if i + 1 < len(found) else len(body)
            section = body[match.start():end]
            clean_section = re.sub(r"<!--.*?-->", "", section, flags=re.S)
            command, expected = check_spec(section)
            if not command:
                errors.append(f"{task}: no code block right after 'ตรวจ:' / 'Check:'")
            if not expected:
                errors.append(f"{task}: no value in backticks after 'ต้องได้:' / 'Expected:'")
            elif expected.startswith("re:"):
                try:
                    re.compile(expected[3:])
                except re.error as exc:
                    errors.append(f"{task}: invalid expected pattern: {exc}")
            info = task_info(section)
            infos[task] = info
            phase_kinds.setdefault(path.stem, set()).add(info["kind"])
            if info["rewind"]:
                rewinds.append((task, info["rewind"]))
            raw_session = SESSION.search(section)
            if raw_session:
                key, err = parse_session(raw_session.group(1))
                if err:
                    errors.append(f"{task}: {err}")
                elif key:
                    session_uses.setdefault(key, []).append((task, info["kind"]))
            if info["kind"] == "other":
                warns.append(f"{task}: no kind (ชนิด / Kind), so the ledger cannot learn from it")
            if not info["allow"]:
                warns.append(f"{task}: no allowed files (แก้ไขได้ / May change), so nothing is protected")
            deliverables = deliverable_patterns(info)
            if any("/" not in p.replace("\\", "/").strip("/") and p.strip() != "*" for p in deliverables):
                warns.append(f"{task}: May change allows root-level file(s); prefer snake_case subfolders like out/")
            if command and SHALLOW_CHECK.search(command) and not DEEP_CHECK.search(command):
                warns.append(f"{task}: shallow Check only tests file existence/size without inspecting content")
            if command and any(MEDIA_EXT.search(p) for p in deliverables) and not MEDIA_PROBE.search(command):
                warns.append(f"{task}: media deliverable in May change without container/stream/duration probe in Check")
            for raw_ref in dict.fromkeys(TOOL_REF.findall(clean_section)):
                ref = raw_ref.replace("\\", "/")
                script_path = project_root / ref
                written_earlier = any(
                    fnmatch.fnmatchcase(ref.casefold(), p.replace("\\", "/").casefold())
                    for u in earlier for p in infos[u]["allow"]
                )
                if script_path.is_file():
                    if ref not in parsed_scripts:
                        try:
                            src = script_path.read_text(encoding="utf-8-sig")
                            ast.parse(src, filename=ref)
                            parsed_scripts[ref] = src
                        except (OSError, SyntaxError) as exc:
                            parsed_scripts[ref] = None
                            errors.append(f"{ref}: invalid Python helper: {exc}")
                    src = parsed_scripts.get(ref)
                    if src and info["style"] == "script" and not written_earlier and TODO_MARK.search(src):
                        errors.append(f"{task}: style is 'script' but {ref} still contains TODO/FIXME/NotImplementedError")
                elif info["style"] == "script" and not written_earlier and has_project_tools:
                    errors.append(f"{task}: style is 'script' but referenced helper {ref} does not exist")
            direction = folder / "steps" / f"{task}.creative.json"
            if info["kind"] == "creative" or direction.is_file():
                if info["kind"] != "creative":
                    errors.append(f"{task}: has {direction.name} but its kind is not creative")
                data = load(direction, errors)
                if data is not None:
                    errors += [f"{direction.name}: {item}" for item in creative.problems(data)]
            more_errors, more_warns = decision_problems(
                task, info, clean_section, project_root, has_project_tools, task_hints(book, task), marks.get(task, " ") != " ",
                lambda name, before=earlier: any(
                    fnmatch.fnmatchcase(name.casefold(), p.replace("\\", "/").casefold())
                    for u in before for p in infos[u]["allow"]))
            errors += more_errors
            warns += more_warns
            if "ถ้าไม่ผ่าน" not in section and "If it fails" not in section:
                warns.append(f"{task}: no fallback (ถ้าไม่ผ่าน / If it fails)")
            if info["style"] in ("steps", "skeleton"):
                if "tools/" not in section and "tools\\" not in section:
                    warns.append(f"{task}: '{info['style']}' task references no prepared file in tools/ (risk: model probes and times out)")
                if not PREFLIGHT.search(section):
                    warns.append(f"{task}: '{info['style']}' task has no preflight (เช็กก่อน / Preflight) block")

    if heads != sorted(heads, key=order):
        errors.append("steps/: tasks are not in order")
    if (folder / "playbook.json").is_file() and book is not None:
        errors += [f"playbook.json: {item}" for item in playbook_problems(book, heads)]
    for key, uses in session_uses.items():
        if len(uses) == 1:
            warns.append(f"{uses[0][0]}: session key '{key}' is used by only one task")
        kinds = {kind for _, kind in uses}
        if "creative" in kinds and len(kinds) > 1:
            names = ", ".join(task for task, _ in uses)
            warns.append(f"session key '{key}' mixes creative and non-creative tasks ({names})")
    for phase, kinds in sorted(phase_kinds.items()):
        alone = len(heads) == 1 and infos[heads[0]]["style"] == "script"  # its own Check is the review
        if kinds & {"code", "transform", "creative"} and "check" not in kinds and not alone:
            warns.append(f"{phase}: has work tasks without a 'check' review/polish task")
    for src, target in rewinds:
        if target not in heads:
            errors.append(f"{src}: on_fail_rewind target '{target}' is not in the plan")
        elif order(target) >= order(src):
            errors.append(f"{src}: on_fail_rewind target '{target}' must come before {src}")
        elif infos.get(src, {}).get("kind") == "check":
            for u in heads:
                if order(target) <= order(u) < order(src) and infos.get(u, {}).get("kind") != "check":
                    overlaps = can_overwrite(infos[src]["allow"], deliverable_patterns(infos[u]))
                    if overlaps:
                        errors.append(
                            f"{src}: check task with on_fail_rewind cannot modify {u} deliverables "
                            f"({', '.join(overlaps)}); emit a separate proof/report file instead")
    for name, items in (("STATE.md", rows), ("steps/", heads)):
        for task in duplicates(items):
            errors.append(f"{name}: {task} appears more than once")
    for task in sorted(set(rows) - set(heads), key=order):
        errors.append(f"{task}: in STATE.md but has no heading in steps/")
    for task in sorted(set(heads) - set(rows), key=order):
        errors.append(f"{task}: in steps/ but not listed in STATE.md")

    if not re.search(r"^## 2\.", state, re.M):
        errors.append("STATE.md: no '## 2.' rules section")
    if not re.search(r"^## 5\.(?!.*^## )", state, re.M | re.S):
        errors.append("STATE.md: '## 5.' log must be the last section")

    pointer = re.search(r"TASK ถัดไป:\*\*\s*(P\d+\.\d+)|NEXT TASK:\*\*\s*(P\d+\.\d+)", state)
    if not pointer:
        errors.append("STATE.md: no 'TASK ถัดไป' / 'NEXT TASK' pointer")
    elif (pointer.group(1) or pointer.group(2)) not in rows:
        errors.append("STATE.md: next task is not in the task table")

    for path, body in text.items():
        limit = LIMITS.get(path.name, STEP_LIMIT)
        if len(body) > limit:
            warns.append(f"{path.name}: {len(body)} characters, limit is {limit}")
        if "{{" in body:
            errors.append(f"{path.name}: template placeholder {{{{...}}}} is still there")
        if len(re.findall(r"^[ \t]*```", body, re.M)) % 2:
            errors.append(f"{path.name}: a code block is not closed")
        for lang, code in FENCE.findall(body):
            try:
                if lang == "python":
                    ast.parse(code)
                elif lang == "json":
                    json.loads(code)
            except (SyntaxError, ValueError) as exc:
                errors.append(f"{path.name}: invalid {lang} block: {exc}")
        for number, line in enumerate(body.splitlines(), 1):
            for word in VAGUE:
                if word in line:
                    warns.append(f"{path.name}:{number}: vague word '{word}'")
    return rows, errors, warns


def main():
    if len(sys.argv) not in (2, 3) or not all(Path(word).is_dir() for word in sys.argv[1:]):
        print(__doc__)
        return 2
    rows, errors, warns = check(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) == 3 else None)
    for item in errors:
        print("ERROR", item)
    for item in warns:
        print("WARN ", item)
    print(f"{len(rows)} tasks, {len(errors)} errors, {len(warns)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

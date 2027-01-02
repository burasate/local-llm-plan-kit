"""Settings in layers: default -> user -> project. Standard library only.

  user      skills/llm-worker/config.json          every setting, except the ones that install.py owns
  project   <project>/.local_llm/settings.json     only settings that cannot weaken the protection

A project file can come from a downloaded repository. That is why it may not touch the allowed models, the
agents, the ignored folders or the pass mark, and why every number has a range.
"""
import copy
from collections import namedtuple

import mix

PROJECT_FILE = (".local_llm", "settings.json")
Setting = namedtuple("Setting", "default kind low high project about")


def _number(default, low, high, about, project=True):
    return Setting(default, "int", low, high, project, about)


def _locked(default, kind, about):
    return Setting(default, kind, None, None, False, about)


SPEC = {
    "model": Setting("PROVIDER/MODEL", "text", None, None, True, "small model. User level: install.py --model"),
    "allowed_models": _locked(["PROVIDER/*"], "list", "models that may run a plan (install.py)"),
    "agents.exam": _locked("local-exam", "text", "agent of the exam (install.py)"),
    "agents.work": _locked("local-worker", "text", "agent of the work (install.py)"),
    "agents.idea": _locked("local-idea", "text", "agent of the ideas (install.py)"),
    "mix.level": Setting(mix.DEFAULT_LEVEL, "level", None, None, True, "auto, agentic or subagent"),
    "mix.target": Setting("", "ratio", None, None, True, "RUN:GUIDE:SOLVE, empty = the share of the level"),
    "timeout_sec.exam": _number(300, 10, 3600, "seconds for one exam call"),
    "timeout_sec.check": _number(300, 10, 7200, "seconds for a check command"),
    "timeout_sec.idea": _number(180, 10, 3600, "seconds for the idea stage"),
    "time_limit.factor": _number(4, 1, 20, "time limit = estimate x this"),
    "time_limit.min_sec": _number(120, 30, 3600, "shortest time limit"),
    "time_limit.default_sec": _number(600, 30, 7200, "time limit of a task without an estimate"),
    "max_attempts": _number(3, 1, 10, "attempts per task"),
    "max_repairs": _number(2, 0, 5, "plan repairs per task before the user is asked"),
    "max_rewinds": _number(1, 0, 5, "automatic rewinds per check task"),
    "budget.baseline_max_tokens": _number(4000, 500, 200_000, "largest empty session"),
    "budget.packet_max_tokens": _number(8000, 500, 200_000, "largest task packet"),
    "budget.work_warn_tokens": _number(16000, 1000, 1_000_000, "warn and reset a shared session above this"),
    "exam.repeat": _number(1, 1, 20, "rounds of exam"),
    "exam.stress_repeat": _number(3, 1, 20, "rounds of stress"),
    "exam.diet_repeat": _number(2, 1, 20, "rounds of diet"),
    "exam.pass_percent": _number(100, 1, 100, "pass mark of the exam", project=False),
    "exam.questions_per_call": _number(4, 1, 20, "questions in one exam call"),
    "ideas": _number(3, 1, 10, "ideas per creative task"),
    "lab.max_rounds": _number(6, 1, 50, "attempts after the baseline in one lab"),
    "lab.repeat": _number(3, 1, 20, "runs per attempt, to see the noise"),
    "bench.screen_runs": _number(2, 1, 20, "bench runs before only two variants are left"),
    "bench.runs": _number(5, 1, 20, "bench runs of the two fastest"),
    "bench.max_copy_mb": _number(200, 1, 10_000, "largest project that bench copies, and largest sample of a lab"),
    "bench.tie_percent": _number(10, 0, 100, "difference that counts as a tie"),
    "ledger_dir": _locked("~/.local/share/local_llm", "text", "folder of the shared statistics"),
    "min_evidence": _number(3, 1, 100, "runs before learn gives advice", project=False),
    "ignore_dirs": _locked([".git", ".local_llm", "node_modules", "__pycache__", ".venv", "Saved", "Intermediate",
                            "DerivedDataCache"], "list", "folders that the file guard does not watch"),
}
# Read by the tool when present, but not part of the default file.
OPTIONAL = {
    "manager_model": _locked("", "text", "name of the planner model for the statistics"),
    "manager_session_export": _locked(True, "bool", "read planner time and tokens from OpenCode"),
}
ALL = {**SPEC, **OPTIONAL}
INSTALLER = ("model", "allowed_models", "agents.exam", "agents.work", "agents.idea")


class SettingsError(ValueError):
    """A setting that does not exist, may not be set there, or has a wrong value."""


def flatten(data, prefix=""):
    """{'exam': {'repeat': 1}} -> {'exam.repeat': 1}"""
    if not isinstance(data, dict):
        raise SettingsError("settings must be a JSON object")
    out = {}
    for key, value in data.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(flatten(value, name + "."))
        else:
            out[name] = value
    return out


def put(data, name, value):
    """Set a dotted key in a nested dict."""
    *folders, last = name.split(".")
    for folder in folders:
        if not isinstance(data.get(folder), dict):
            data[folder] = {}
        data = data[folder]
    data[last] = value


def remove(data, name):
    """Delete a dotted key or a whole group, and the groups it leaves empty. False when it is not there."""
    *folders, last = name.split(".")
    trail = [data]
    for folder in folders:
        if not isinstance(trail[-1].get(folder), dict):
            return False
        trail.append(trail[-1][folder])
    if last not in trail[-1]:
        return False
    del trail[-1][last]
    for parent, folder in reversed(list(zip(trail, folders))):
        if not parent[folder]:
            del parent[folder]
    return True


def check_value(name, value):
    """Raise SettingsError when the value has the wrong type or is out of range."""
    spec = ALL[name]
    if spec.kind == "int":
        # bool is an int in Python, but true is never a sensible number here.
        if isinstance(value, bool) or not isinstance(value, int) or not spec.low <= value <= spec.high:
            raise SettingsError(f"{name} must be a whole number from {spec.low} to {spec.high}, not {value!r}")
    elif spec.kind == "bool":
        if not isinstance(value, bool):
            raise SettingsError(f"{name} must be true or false, not {value!r}")
    elif spec.kind == "list":
        if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
            raise SettingsError(f"{name} must be a list of texts")
    elif not isinstance(value, str):
        raise SettingsError(f"{name} must be text, not {value!r}")
    elif spec.kind in ("level", "ratio"):
        try:
            mix.resolve({"level" if spec.kind == "level" else "target": value})
        except ValueError as exc:
            raise SettingsError(f"{name}: {exc}") from exc


def check_key(name, scope):
    """Raise SettingsError when this setting does not exist or may not be changed at this level."""
    if name not in ALL:
        near = [key for key in ALL if name and (name in key or key.split(".")[-1] == name.split(".")[-1])]
        raise SettingsError(f"unknown setting {name}" + (f". Did you mean {', '.join(near)}?" if near else ""))
    if scope == "project" and not ALL[name].project:
        raise SettingsError(f"{name} cannot be set for a project, because it protects the user")
    if scope == "user" and name in INSTALLER:
        raise SettingsError(f"{name} belongs to install.py. Use: python install.py --model provider/model")


def problems(data, scope):
    """Every mistake in one settings file, as text."""
    try:
        flat = flatten(data)
    except SettingsError as exc:
        return [str(exc)]
    out = []
    for name, value in flat.items():
        try:
            if scope == "project" or name not in INSTALLER:  # install.py wrote these into the user file
                check_key(name, scope)
            check_value(name, value)
        except SettingsError as exc:
            out.append(str(exc))
    return out


def defaults():
    data = {}
    for name, spec in SPEC.items():
        put(data, name, copy.deepcopy(spec.default))
    return data


def combine(user, project=None):
    """Return (settings, {dotted key: where it came from}).

    The user file keeps unknown keys, as it always did. A project file with any mistake is refused as a whole,
    so a typing error or a hostile file never runs half applied.
    """
    wrong = problems(project or {}, "project")
    if wrong:
        raise SettingsError("; ".join(wrong))
    merged, source = defaults(), {name: "default" for name in SPEC}
    level, target = mix.resolve(None)
    for scope, data in (("user", user), ("project", project or {})):
        flat = flatten(data)
        for name, value in flat.items():
            if name in SPEC and scope == "user" and value == SPEC[name].default:
                continue  # install.py writes the defaults into the user file
            put(merged, name, copy.deepcopy(value))
            source[name] = scope
        # Level and share belong together: a new level never keeps the share of the layer below.
        if scope == "user" or flat.get("mix.level") or flat.get("mix.target"):
            own = {"level": flat.get("mix.level") or level, "target": flat.get("mix.target")}
            try:
                level, target = mix.resolve(own)
            except ValueError as exc:
                raise SettingsError(f"mix: {exc}") from exc
            if flat.get("mix.level") and not flat.get("mix.target") and source["mix.target"] != "default":
                source["mix.target"] = scope
    merged["mix"] = {"level": level, "target": mix.format_ratio(target)}
    return merged, source


def change(data, name, value, scope, allowed=None):
    """Return a copy of one settings file with the new value. `allowed` tests a model name."""
    check_key(name, scope)
    check_value(name, value)
    if name == "model" and allowed is not None and not allowed(value):
        raise SettingsError(f"{value} is not in the allowed models of the user")
    data = copy.deepcopy(data)
    put(data, name, value)
    return data

"""Install, update, inspect or remove the kit in an OpenCode config folder.

  python install.py --list-models             models that OpenCode can use
  python install.py --model provider/model    install, or change the model
  python install.py                           update, keep the current model and settings
  python install.py --status                  what is installed and what was edited
  python install.py --uninstall               remove the kit, keep statistics and backups
  python install.py --uninstall --purge       remove those too

Add --dry-run to change nothing, --json for one machine-readable result,
and --target DIR for another OpenCode config folder.

Standard library only. It never reads or edits opencode.json(c).
Exit code: 0 = ok, 1 = failed and nothing was changed, 2 = wrong usage.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # keep the repo clean
sys.path.insert(0, str(HERE / "skills" / "llm-worker" / "scripts"))
import ledger  # noqa: E402
import local_llm as tool  # noqa: E402

VERSION = (HERE / "VERSION").read_text(encoding="utf-8").strip()
SKILLS = ("llm-manager", "llm-worker", "llm-setting", "llm-help")
HOME = Path("skills/llm-worker")
CONFIG, LOCK, MANIFEST = HOME / "config.json", HOME / "agents.lock.json", HOME / "install.json"
# Names before 0.2.0. An update moves the settings and removes the old folders.
OLD_SKILLS = {"llm-manager": "plan-for-local", "llm-worker": "run-local-plan"}
OLD_HOME = Path("skills/run-local-plan")


class InstallError(Exception):
    """Something the user or the installing agent has to fix."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dump(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_json(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise InstallError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path} must hold a JSON object")
    return data


def merge(defaults, own):
    """Keep every value the user set and add keys that are new in this version."""
    out = dict(defaults)
    for key, value in own.items():
        both = isinstance(value, dict) and isinstance(defaults.get(key), dict)
        out[key] = merge(defaults[key], value) if both else value
    return out


# ---------- OpenCode ----------

def opencode(*words):
    exe = shutil.which("opencode.cmd") or shutil.which("opencode")
    if not exe:
        raise InstallError("opencode is not on PATH")
    try:
        run = subprocess.run([exe, *words], capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"opencode {words[0]} failed: {exc}") from exc
    if run.returncode != 0:
        raise InstallError(f"opencode {words[0]} failed: {run.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return run.stdout.decode("utf-8", "replace")


def list_models():
    version = re.search(r"(\d+)\.\d+", opencode("--version"))
    if not version or int(version.group(1)) < 2:
        raise InstallError("this kit needs OpenCode 2 or newer")
    return [line.strip() for line in opencode("models").splitlines() if re.fullmatch(r"\s*[^\s/]+/\S+\s*", line)]


# ---------- files ----------

def kit_files():
    """Return {relative path: source file}. Generated files are not included."""
    files = {Path("agents") / path.name: path for path in sorted((HERE / "agents").glob("local-*.md"))}
    files.update({Path("commands") / path.name: path for path in sorted((HERE / "commands").glob("llm-*.md"))})
    for skill in SKILLS:
        for path in sorted((HERE / "skills" / skill).rglob("*")):
            relative = path.relative_to(HERE)
            if path.is_file() and "__pycache__" not in path.parts and relative not in (CONFIG, LOCK, MANIFEST):
                files[relative] = path
    return files


def installed_json(target, path):
    """Read a file of the installed kit, also when it still has the old folder name."""
    return read_json(target / path) or read_json(target / OLD_HOME / path.name)


def old_paths(target):
    """Files that a version before 0.2.0 left under the old skill names."""
    if not any((target / OLD_HOME / path.name).is_file() for path in (CONFIG, LOCK, MANIFEST)):
        return []  # a folder with this name that is not ours
    names = [Path(name) for name in read_json(target / OLD_HOME / MANIFEST.name).get("files", {})]
    if not names:  # the first versions had no manifest
        names = [Path("skills", OLD_SKILLS[path.parts[1]], *path.parts[2:])
                 for path in kit_files() if path.parts[0] == "skills" and path.parts[1] in OLD_SKILLS]
    if any(path.is_absolute() or ".." in path.parts for path in names):
        raise InstallError("the old install.json was edited: a path leaves the config folder")
    names += [OLD_HOME / path.name for path in (CONFIG, LOCK, MANIFEST)]
    return [path for path in dict.fromkeys(names) if path.parts[0] == "skills" and (target / path).is_file()]


def build(target, model):
    """Return (settings, {relative path: bytes}) for this version."""
    own = installed_json(target, CONFIG)
    config = merge(read_json(HERE / "config.example.json"), own)
    if model:
        if model.split("#")[0] not in list_models():
            raise InstallError(f"{model} is not in 'opencode models'. Run --list-models and ask the user")
        config["model"] = model
        if not any(tool.fnmatch.fnmatchcase(model, pattern) for pattern in config["allowed_models"]):
            config["allowed_models"] = [model.split("/")[0] + "/*"]
    if config["model"] == "PROVIDER/MODEL":
        raise InstallError("no model chosen. Run --list-models, ask the user, then use --model provider/model")
    files, lock = {}, {}
    for relative, source in kit_files().items():
        data = source.read_bytes()
        if relative.parts[0] == "agents":
            text = data.decode("utf-8").replace("{{MODEL}}", config["model"])
            lock[source.stem] = tool.agent_hash(text)
            data = text.encode("utf-8")
        files[relative] = data
    files[LOCK] = dump(lock)
    files[CONFIG] = dump(config)
    files[MANIFEST] = dump({"version": VERSION, "files": {path.as_posix(): digest(data)
                                                          for path, data in files.items() if path != CONFIG}})
    return config, files


def installed_paths(target):
    """Files of the installed version, or of this one when it has no manifest."""
    names = [Path(name) for name in read_json(target / MANIFEST).get("files", {})]
    if any(path.is_absolute() or ".." in path.parts for path in names):
        raise InstallError(f"{MANIFEST.as_posix()} was edited: a path leaves the config folder")
    return [path for path in dict.fromkeys([*(names or kit_files()), CONFIG, LOCK, MANIFEST, *old_paths(target)])
            if (target / path).is_file()]


def refuse_while_running(target):
    config = installed_json(target, CONFIG)
    if not config:
        return  # not installed here, so nothing here can be running
    folder = ledger.shared_dir(config) / "running"
    for path in folder.glob("ses_*.json"):
        pid = read_json(path).get("pid")
        if isinstance(pid, int) and tool.is_running(pid):
            raise InstallError(f"a plan is running now (process {pid}). Wait for it to finish")


def apply(target, write, remove):
    """Do every change or none of them. Return the backup folder, if one was needed."""
    replaced = [path for path in [*write, *remove] if (target / path).is_file()]
    backup = None
    if replaced:
        backup = target / "backups" / f"local-llm-kit-{datetime.now():%Y%m%d-%H%M%S-%f}"
        for path in replaced:
            (backup / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target / path, backup / path)
    try:
        for path, data in write.items():
            place = target / path
            place.parent.mkdir(parents=True, exist_ok=True)
            temp = place.with_name(place.name + ".new")
            try:
                temp.write_bytes(data)
                os.replace(temp, place)
            finally:
                temp.unlink(missing_ok=True)
        for path in remove:
            (target / path).unlink()
    except BaseException as exc:
        for path in write:
            if path not in replaced and (target / path).is_file():
                (target / path).unlink()
        for path in replaced:
            shutil.copy2(backup / path, target / path)
        clean_folders(target)
        if isinstance(exc, OSError):
            raise InstallError(f"{exc}. Everything was put back") from exc
        raise
    return backup


def clean_folders(target):
    """Remove folders of the kit that are empty now. Files that the user added stay."""
    for skill in [*SKILLS, *OLD_SKILLS.values()]:
        root = target / "skills" / skill
        if not root.is_dir():
            continue
        shutil.rmtree(root / "scripts" / "__pycache__", ignore_errors=True)
        for folder in [*sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True), root]:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()


# ---------- commands ----------

def install(target, model, dry_run):
    refuse_while_running(target)
    before = installed_json(target, MANIFEST).get("version")
    config, files = build(target, model)
    write = {path: data for path, data in files.items()
             if not (target / path).is_file() or (target / path).read_bytes() != data}
    known = read_json(target / MANIFEST).get("files", {})
    old = old_paths(target)
    remove = [path for path in installed_paths(target)
              if (path.as_posix() in known or path in old) and path not in files]
    result = {"action": "install", "version": VERSION, "previous_version": before, "model": config["model"],
              "allowed_models": config["allowed_models"], "target": str(target),
              "add": [p.as_posix() for p in write if not (target / p).is_file()],
              "update": [p.as_posix() for p in write if (target / p).is_file()],
              "remove": [p.as_posix() for p in remove], "backup": None, "changed": False,
              "doctor": [sys.executable, "-X", "utf8", str(target / HOME / "scripts/local_llm.py"), "doctor"]}
    if not dry_run and (write or remove):
        backup = apply(target, write, remove)
        clean_folders(target)
        result.update({"changed": True, "backup": str(backup) if backup else None})
    return result


def uninstall(target, purge, dry_run):
    refuse_while_running(target)
    config = installed_json(target, CONFIG)
    paths = installed_paths(target)
    result = {"action": "uninstall", "target": str(target), "remove": [p.as_posix() for p in paths],
              "backup": None, "changed": False}
    statistics = ledger.shared_dir(config)
    if not dry_run and paths:
        result.update({"backup": str(apply(target, {}, paths)), "changed": True})
        clean_folders(target)
    if purge and not dry_run:
        # Only names that the kit creates, because ledger_dir can be any folder.
        for name in ("ledger.jsonl", "lessons.md", "probes.jsonl", "kb.md"):
            (statistics / name).unlink(missing_ok=True)
        for folder_name in ("running", "active_prep", "snippets"):
            shutil.rmtree(statistics / folder_name, ignore_errors=True)
        if statistics.is_dir() and not any(statistics.iterdir()):
            statistics.rmdir()
        for folder in (target / "backups").glob("local-llm-kit-*"):
            shutil.rmtree(folder, ignore_errors=True)
        result.update({"backup": None, "changed": True})
    left = [path for path in [statistics, *sorted((target / "backups").glob("local-llm-kit-*"))] if path.exists()]
    left += [target / "skills" / skill for skill in SKILLS if (target / "skills" / skill).exists()]
    result["left"] = [str(path) for path in left] if not dry_run else []
    result["note"] = "A model variant that you added to opencode.json(c) yourself is still there."
    return result


def status(target):
    manifest = installed_json(target, MANIFEST)
    config = installed_json(target, CONFIG)
    files = manifest.get("files", {})
    edited = [name for name, value in files.items()
              if (target / name).is_file() and digest((target / name).read_bytes()) != value]
    missing = [name for name in files if not (target / name).is_file()]
    return {"action": "status", "installed": bool(manifest or installed_paths(target)),
            "version": manifest.get("version"), "available_version": VERSION, "model": config.get("model"),
            "allowed_models": config.get("allowed_models"), "edited": edited, "missing": missing,
            "healthy": bool(manifest) and not edited and not missing, "target": str(target)}


def show(result):
    for key, value in result.items():
        if isinstance(value, list) and key not in ("doctor", "allowed_models"):
            print(f"{key}: {len(value)}")
            for item in value:
                print(f"  {item}")
        elif key == "doctor":
            print("next: " + subprocess.list2cmdline(value))
        else:
            print(f"{key}: {', '.join(value) if isinstance(value, list) else value}")


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--list-models", action="store_true")
    action.add_argument("--status", action="store_true")
    action.add_argument("--uninstall", action="store_true")
    action.add_argument("--model", metavar="PROVIDER/MODEL")
    parser.add_argument("--purge", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--target", type=Path, default=Path.home() / ".config" / "opencode")
    args = parser.parse_args()
    if args.purge and not args.uninstall:
        parser.error("--purge needs --uninstall")
    if sys.version_info < (3, 10):
        parser.error("needs Python 3.10 or newer")
    target = args.target.expanduser().resolve()
    try:
        if args.list_models:
            result = {"action": "list-models", "models": list_models(),
                      "note": "OpenCode does not say which models are local. Ask the user."}
        elif args.status:
            result = status(target)
        elif args.uninstall:
            result = uninstall(target, args.purge, args.dry_run)
        else:
            result = install(target, args.model, args.dry_run)
    except (InstallError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) if args.json else f"ERROR {exc}")
        return 1
    if args.json:
        print(json.dumps({"ok": True, "dry_run": args.dry_run, **result}, ensure_ascii=False, indent=2))
    else:
        show({**({"dry run": "nothing was changed"} if args.dry_run else {}), **result})
    return 0


if __name__ == "__main__":
    sys.exit(main())

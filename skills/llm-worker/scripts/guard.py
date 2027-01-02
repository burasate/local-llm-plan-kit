"""Detect files that a task changed without permission. Read-only, standard library only."""
import fnmatch
import hashlib
import os
from pathlib import Path

KIT_TMP = (".tmp", "llm")  # temporary files of this kit, inside the project
SMALL_HASH_LIMIT = 1_048_576  # bytes; detects same-size overwrites within one clock tick


def snapshot(root, ignore_dirs, skip=()):
    """Return {relative path: [size, mtime_ns, optional sha1]}. `skip` holds absolute paths to leave out."""
    root = Path(root).resolve()
    # Always left out, also when the settings of the user are older than this folder.
    skip = {os.path.normcase(str(path)) for path in (*skip, root.joinpath(*KIT_TMP))}
    ignored = {name.casefold() for name in ignore_dirs}
    files = {}
    for folder, names, entries in os.walk(root):
        names[:] = [n for n in names if n.casefold() not in ignored
                    and os.path.normcase(os.path.join(folder, n)) not in skip]
        for name in entries:
            path = os.path.join(folder, name)
            if os.path.normcase(path) in skip:
                continue
            try:
                info = os.stat(path)
            except OSError:
                continue  # deleted while walking, or a broken link
            # Lists, not tuples, so a snapshot survives a round trip through JSON.
            entry = [info.st_size, info.st_mtime_ns]
            if info.st_size <= SMALL_HASH_LIMIT:
                try:
                    entry.append(hashlib.sha1(Path(path).read_bytes()).hexdigest())
                except OSError:
                    pass
            files[Path(path).relative_to(root).as_posix()] = entry
    return files


def allowed(path, patterns):
    return any(fnmatch.fnmatchcase(path.casefold(), pattern.replace("\\", "/").casefold())
               for pattern in patterns)


def compare(before, after, patterns):
    """Return (existing files changed or deleted, new files), both outside `patterns`."""
    changed = [path for path, info in before.items()
               if after.get(path) != info and not allowed(path, patterns)]
    extra = [path for path in after if path not in before and not allowed(path, patterns)]
    return sorted(changed), sorted(extra)

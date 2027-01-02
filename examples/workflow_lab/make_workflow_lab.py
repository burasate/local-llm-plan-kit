"""Create a finished lab that shows the whole loop. Usage: make_workflow_lab.py <project folder>

The workflow: find the beats in data that a sensor recorded. The user takes the highest sample above a limit.
The lab shows that the centre of mass is closer to the real beat (02), and that skipping samples to save time
loses beats (03). Run `lab check`, then `lab run` for 01, 02 and 03, then `lab promote ... 02`.
"""
import json
import random
import shutil
import sys
from pathlib import Path

ATTEMPT = '''"""Find the beats in signal.csv. Usage: run.py <input folder> <output folder>"""
import json
import sys
from pathlib import Path

LIMIT, GAP, STEP, CENTRE = 30, 20, 1, False

source, output = Path(sys.argv[1]), Path(sys.argv[2])
values = [float(line.split(",")[1]) for line in (source / "signal.csv").read_text(encoding="utf-8").split()[1:]]
beats = []
for place in range(0, len(values), STEP):
    if values[place] < LIMIT:
        continue
    if beats and place - beats[-1][-1] < GAP:
        beats[-1].append(place)
    else:
        beats.append([place])
found = []
for group in beats:
    if CENTRE:
        found.append(sum(place * values[place] for place in group) / sum(values[place] for place in group))
    else:
        found.append(max(group, key=lambda place: values[place]))
(output / "beats.json").write_text(json.dumps(found), encoding="utf-8")
'''
MEASURE = '''"""Compare beats.json with the real beats. Usage: measure.py <case folder> <output folder>"""
import json
import sys
from pathlib import Path

case, output = Path(sys.argv[1]), Path(sys.argv[2])
want = json.loads((case / "expected/beats.json").read_text(encoding="utf-8"))
try:
    got = [float(beat) for beat in json.loads((output / "beats.json").read_text(encoding="utf-8"))]
except (OSError, ValueError, TypeError):
    got = None  # no readable output is a result, not a crash
complete = got is not None and len(got) == len(want)
error = sum(abs(a - b) for a, b in zip(got, want)) / len(want) if complete else None
print(json.dumps({"complete": complete, "found": None if got is None else len(got), "error": error}))
'''
SPEC = {
    "goal": "Find every beat, as close to the real moment as possible",
    "run": ["{python}", "{attempt}/run.py", "{input}", "{output}"],
    "measure": ["{python}", "{lab}/measure.py", "{case}", "{output}"],
    "gates": {"complete": {"equals": True}, "error": {"max": 6}},
    "primary": {"name": "error", "better": "lower", "min_gain": 0.1},
}
NOTES = {"02_centre": "Use the centre of mass of each beat instead of its highest sample. The error should drop",
         "03_fewer_samples": "Read every 12th sample to save time. It should still find every beat"}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def record(folder, seed):
    """A signal with five beats. The height inside a beat is noisy, so its highest sample is off centre."""
    noise, beats, place = random.Random(seed), [], 0
    for _ in range(5):
        place += noise.randint(40, 70)
        beats.append(place)
    values = [noise.uniform(0, 15) for _ in range(place + 40)]
    for beat in beats:
        for offset in range(-4, 5):
            values[beat + offset] = 80 - 6 * abs(offset) + noise.uniform(-18, 18)
    write(folder / "input/signal.csv", "sample,value\n" + "".join(f"{n},{v:.2f}\n" for n, v in enumerate(values)))
    write(folder / "expected/beats.json", json.dumps(beats))
    return beats


def main(project):
    room = project.resolve() / "lab" / "find_beats"
    if room.exists():
        raise SystemExit(f"{room} exists already")
    for name, seed in (("tune/a", 1), ("tune/b", 2), ("holdout/c", 3), ("holdout/d", 4)):
        record(room / "samples" / name, seed)
    for name, change in (("good/exact", lambda beats: beats), ("bad/one_missing", lambda beats: beats[1:]),
                         ("bad/shifted", lambda beats: [beat + 9 for beat in beats])):
        beats = record(room / "samples" / name, 5)
        write(room / "samples" / name / "output/beats.json", json.dumps(change(beats)))
    write(room / "samples/bad/not_json/output/beats.json", "[1, 2")
    shutil.copytree(room / "samples/good/exact/expected", room / "samples/bad/not_json/expected")
    write(room / "measure.py", MEASURE)
    write(room / "attempts/01_baseline/run.py", ATTEMPT)
    write(room / "attempts/02_centre/run.py", ATTEMPT.replace("CENTRE = 30, 20, 1, False", "CENTRE = 30, 20, 1, True"))
    write(room / "attempts/03_fewer_samples/run.py", ATTEMPT.replace("CENTRE = 30, 20, 1, False", "CENTRE = 30, 20, 12, False"))
    for name, why in NOTES.items():
        write(room / "attempts" / name / "NOTE.md", why + "\n")
    write(room / "LAB.md", f"# LAB - find_beats\n\n## Goal\n\n{SPEC['goal']}\n\n## The workflow as the user does it\n\n"
          "1. signal.csv -> take the highest sample of every group above 30 -> beats.json\n")
    write(room / ".gitignore", "outputs/\n")
    write(room / ".ignore", "*\n")
    write(room / "lab.json", json.dumps(SPEC, indent=2) + "\n")
    print("lab created", room)


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]))

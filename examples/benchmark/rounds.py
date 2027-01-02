"""The five jobs of the benchmark. Same workflow, different difficulty. Standard library only.

The answer is added up while the rows are made, from the clean values. It never comes from reading the files again,
so a mistake in a parser cannot hide in the answer.

Usage: python rounds.py <folder> [<set number>]   writes round1..round5 to look at, with answer.json next to each
"""
import csv
import io
import json
import random
import sys
from pathlib import Path

FPS = 24
RULES = """# RULES: รวมรายงานช็อตเป็นยอดเฟรมต่อคน

1. อ่านทุกไฟล์ใน `incoming/` (`.csv`, `.tsv`, `.txt`) แถวแรกคือหัวตาราง ลำดับคอลัมน์และตัวคั่นต่างกันได้ในแต่ละไฟล์
2. ตัวคั่นเป็น `,` `;` `|` หรือ tab ช่องที่มีตัวคั่นอยู่ข้างในจะครอบด้วย `"`
3. ไฟล์เป็น UTF-8 (มีหรือไม่มี BOM), UTF-16 (มี BOM) หรือ Windows-874 (ภาษาไทย)
4. หัวคอลัมน์ที่มีความหมายเดียวกัน (ไม่สนตัวพิมพ์เล็กใหญ่):
   - ช็อต: `shot`, `ช็อต`
   - คน: `artist`, `name`, `ผู้ทำ`
   - ปริมาณ: `frames`, `amount`, `จำนวน`
   - สถานะ: `status`, `สถานะ`
5. แถวที่ทุกช่องเหมือนกับแถวก่อนหน้าในไฟล์เดียวกัน คือ export ซ้ำ ให้นับครั้งเดียว
6. ไม่นับแถวที่สถานะเป็น `omit` (ไม่สนตัวพิมพ์เล็กใหญ่)
7. ชื่อคน: ไม่สนตัวพิมพ์เล็กใหญ่ ช่องว่างหัวท้าย ช่องว่างที่ซ้ำกัน และจุดท้ายชื่อ แล้วเทียบกับ `people.csv`
   ซึ่งมีชื่อจริงใน `official` และชื่ออื่นใน `aliases` คั่นด้วย `|` ผลลัพธ์ใช้ชื่อใน `official` ตามที่เขียนไว้
8. คนที่ไม่มีใน `people.csv`: ยุบช่องว่าง ตัดจุดท้ายชื่อ แล้วให้แต่ละคำขึ้นต้นด้วยตัวใหญ่ ที่เหลือตัวเล็ก
   เช่น `  JOHN   DOE.` เป็น `John Doe`
9. ปริมาณเป็นเฟรม: `1250`, `1,250`, `1250.0`, `1250 f` เป็นวินาที: `5s`, `5.5 sec` หรือเป็นนาที:วินาที: `1:30`
   เวลาแปลงเป็นเฟรมด้วย 24 เฟรมต่อวินาที
10. ปริมาณที่ว่าง, `-` หรือ `n/a` ไม่รวมในยอด แต่นับใน `skipped` (ไม่นับแถว `omit` และแถวที่ซ้ำ)
11. เขียน `out/totals.json` เป็น UTF-8:
    `{"totals": {"ชื่อ": จำนวนเฟรมเป็นจำนวนเต็ม, ...}, "skipped": จำนวนเต็ม}` ใส่เฉพาะคนที่มียอด
"""
PEOPLE = [("Somchai P.", ["Chai", "S. Phrom"]), ("Aree K.", ["Aree Kaew"]), ("Mana T.", ["Mana Thong", "MT"]),
          ("สุดา ใจดี", ["Suda J.", "น้องดา"]), ("วิชัย แสงทอง", ["Wichai S.", "พี่ชัย"])]
NEW_PEOPLE = ["Lena Vogt", "Omar Haddad"]
HEADS = {"plain": ("shot", "artist", "frames", "status"), "mixed": ("Shot", "NAME", "Amount", "Status"),
         "thai": ("ช็อต", "ผู้ทำ", "จำนวน", "สถานะ")}
# What makes each round hard. The first two rows of every file stay normal.
ROUNDS = {
    1: {"about": "names typed in many ways, repeated rows", "names": True},
    2: {"about": "Thai files in different encodings", "names": True, "thai": True, "encodings": ("utf-8", "cp874", "utf-16")},
    3: {"about": "other separators and column names", "names": True, "separators": ",;|\t", "heads": ("mixed", "thai", "plain"),
        "shuffle": True},
    4: {"about": "frames, seconds and minutes mixed, missing values", "names": True, "units": True, "missing": True},
    5: {"about": "everything together, and new people", "names": True, "thai": True, "units": True, "missing": True,
        "encodings": ("utf-8-sig", "cp874", "utf-16", "utf-8"), "separators": ",;|\t", "heads": ("thai", "mixed", "plain"),
        "shuffle": True, "new": True},
}


def typed(rng, person, aliases, messy):
    """The name as somebody typed it."""
    if not messy:
        return person
    name = rng.choice([person, person, *aliases])
    change = rng.choice(["none", "upper", "lower", "spaces", "ends", "dot"])
    if change == "upper":
        return name.upper()
    if change == "lower":
        return name.lower()
    if change == "spaces":
        return name.replace(" ", "   ")
    if change == "ends":
        return f"  {name} "
    if change == "dot":
        return name.rstrip(".") if name.endswith(".") else name + "."
    return name


def amount(rng, units, missing):
    """Return (text, frames). Frames is None for a missing value."""
    if missing and rng.random() < .12:
        return rng.choice(["", "-", "n/a", "N/A"]), None
    if units and rng.random() < .5:
        if rng.random() < .5:
            half = rng.randint(2, 180)  # half seconds, so the result is always a whole number of frames
            number = f"{half / 2:g}"
            return number + rng.choice(["s", " s", " sec"]), half * FPS // 2
        minutes, seconds = rng.randint(0, 3), rng.randint(1, 59)
        return f"{minutes}:{seconds:02d}", (minutes * 60 + seconds) * FPS
    frames = rng.randint(20, 4000)
    return rng.choice([str(frames), f"{frames:,}", f"{frames}.0", f"{frames} f"]), frames


def make_round(number, series=1):
    """Return ({file name: bytes}, answer) for one round. The same numbers always give the same files."""
    rules = ROUNDS[number]
    rng = random.Random(f"round-{series}-{number}")
    people = PEOPLE if rules.get("thai") else PEOPLE[:3]
    people = [*people, *((name, []) for name in NEW_PEOPLE if rules.get("new"))]
    encodings = rules.get("encodings", ("utf-8",) * 3)
    files, totals, skipped = {}, {}, 0
    for index, encoding in enumerate(encodings):
        separators, heads = rules.get("separators", ","), rules.get("heads", ("plain",))
        separator, head = separators[index % len(separators)], HEADS[heads[index % len(heads)]]
        order = list(range(4))
        if rules.get("shuffle"):
            rng.shuffle(order)
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=separator, lineterminator="\n")
        writer.writerow([head[place] for place in order])
        for row in range(rng.randint(28, 40)):
            person, aliases = rng.choice(people)
            text, frames = amount(rng, rules.get("units") and row > 1, rules.get("missing") and row > 1)
            status = rng.choice(["done", "done", "wip", "Omit" if rng.random() < .5 else "omit"])
            # The shot is unique, so two rows are only ever the same when one is a repeat.
            cells = (f"SH{index + 1}{row:02d}0", typed(rng, person, aliases, rules.get("names") and row > 1), text, status)
            for _ in range(rng.choice([1] * 7 + [2, 3])):
                writer.writerow([cells[place] for place in order])
            if status.lower() == "omit":
                continue
            if frames is None:
                skipped += 1
            else:
                totals[person] = totals.get(person, 0) + frames
        suffix = ".tsv" if separator == "\t" else ".txt" if separator == "|" else ".csv"
        files[f"incoming/report_{index + 1}{suffix}"] = buffer.getvalue().encode(encoding)
    table = "official,aliases\n" + "".join(f"{name},{'|'.join(aliases)}\n" for name, aliases in PEOPLE)
    files["people.csv"] = table.encode("utf-8")
    files["RULES.md"] = RULES.encode("utf-8")
    return files, {"totals": totals, "skipped": skipped}


def write_round(folder, number, series=1):
    """Put the files of one round in a project folder. Old incoming files are removed. Return the answer."""
    folder = Path(folder)
    files, answer = make_round(number, series)
    for old in (folder / "incoming").glob("*"):
        old.unlink()
    for name, data in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    return answer


def judge(folder, number, series=1):
    """Compare out/totals.json with the answer. Return {"ok", "right", "of", "problem"}."""
    files, answer = make_round(number, series)
    want = {**answer["totals"], "skipped": answer["skipped"]}
    result = {"ok": False, "right": 0, "of": len(want), "problem": ""}
    changed = [name for name, data in files.items()
               if not (Path(folder) / name).is_file() or (Path(folder) / name).read_bytes() != data]
    try:
        got = json.loads((Path(folder) / "out/totals.json").read_text(encoding="utf-8-sig"))
        have = {**got["totals"], "skipped": got["skipped"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {**result, "problem": f"no readable out/totals.json: {type(exc).__name__}"}
    # True == 1 in Python, and 12.0 is not the whole number that the rules ask for.
    result["right"] = sum(type(have.get(name)) is int and have[name] == value for name, value in want.items())
    extra = sorted(set(have) - set(want))
    wrong = [f"{name}: {have.get(name)} instead of {value}" for name, value in want.items()
             if type(have.get(name)) is not int or have[name] != value]
    notes = [*wrong, *(f"unknown person {name}" for name in extra), *(f"changed {name}" for name in changed)]
    return {**result, "ok": not notes, "problem": "; ".join(notes)[:400]}


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    for item in ROUNDS:
        target = Path(sys.argv[1]) / f"round{item}"
        found = write_round(target, item, int(sys.argv[2]) if len(sys.argv) == 3 else 1)
        (target / "answer.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
        print(target, found)

"""Turn the results of run.py into tables and a chart. Standard library only.

Usage: python report.py import <work folder>   copy the results into results/ without private names, then build
       python report.py build                  write RESULTS.md, chart.svg and the block in the README of this kit
       python report.py show <work folder>     print the tables of a run that may still be going on

Every number in the README block is calculated here. `tests/test_benchmark.py` fails when the README is out of date.
"""
import json
import math
import re
import sys
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
README = HERE.parents[1] / "README.md"
SAVED = HERE / "results"
START, END = "<!-- benchmark:start (made by examples/benchmark/report.py) -->", "<!-- benchmark:end -->"
ARMS = {"solo": "A: โมเดลใหญ่ทำเอง", "coach": "B: พี่สอนน้อง", "alone": "C: โมเดลเล็กลำพัง"}
COLORS = {"solo": "#8b5cf6", "coach": "#10b981", "alone": "#f59e0b"}
MAIN = ("solo", "coach")  # the two that are compared over full sets
KINDS = ("fresh", "write", "read", "out")
# Price of each kind of token compared with one new input token, from the public price list of Claude.
WEIGHTS = {"fresh": 1, "write": 1.25, "read": .1, "out": 5}


def load(folder):
    """Return (about, rows) and check that no round is counted twice."""
    folder = Path(folder)
    about = json.loads((folder / "about.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    keys = [(row["set"], row["arm"], row["round"]) for row in rows]
    if len(keys) != len(set(keys)):
        raise SystemExit("results.jsonl has the same round twice")
    return about, sorted(rows, key=lambda row: (row["set"], list(ARMS).index(row["arm"]), row["round"]))


def load_shortcut(folder):
    """Rounds 2 and 3 of `coach`, measured again with `lab handover` of kit 0.8.0. Empty when there are none."""
    path = Path(folder) / "shortcut.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


def tokens(row, who):
    return sum(row[who][kind] for kind in KINDS)


def price(row, who):
    return sum(row[who][kind] * WEIGHTS[kind] for kind in KINDS)


def short(value):
    """12,345,678 -> 12.3M, 1,234,567 -> 1.23M, 45,600 -> 46K, 0 -> 0."""
    if value >= 999_500:
        return f"{value / 1e6:.1f}M" if value >= 1e7 else f"{value / 1e6:.2f}M"
    return f"{value / 1e3:.0f}K" if value >= 1000 else f"{value:.0f}"


def spread(values, form=short):
    """Median, and the lowest and highest value when they look different."""
    low, high = form(min(values)), form(max(values))
    return form(median(values)) + (f" ({low}–{high})" if low != high else "")


def clock(seconds):
    return f"{int(seconds + .5) // 60}:{int(seconds + .5) % 60:02d}"


class Report:
    def __init__(self, about, rows, shortcut=()):
        # Only sets that `solo` and `coach` both finished can be compared.
        full = {item for item in {row["set"] for row in rows}
                if all(sum((row["set"], row["arm"]) == (item, arm) for row in rows) == 5 for arm in MAIN)}
        self.about, self.rows, self.sets = about, [row for row in rows if row["set"] in full], sorted(full)
        if not full:
            raise SystemExit("no set is finished yet")
        self.shortcut = {(row["set"], row["round"]): row for row in shortcut if row["set"] in full}

    def pick(self, arm, number=None):
        return [row for row in self.rows if row["arm"] == arm and number in (None, row["round"])]

    def one(self, series, arm, number):
        return next(row for row in self.pick(arm, number) if row["set"] == series)

    def sums(self, arm, measure, numbers=range(1, 6)):
        """One sum for each set."""
        return [sum(measure(row) for row in self.pick(arm) if row["set"] == item and row["round"] in numbers) for item in self.sets]

    def right(self, arm, number=None):
        rows = self.pick(arm, number)
        return f"{sum(row['ok'] for row in rows)}/{len(rows)}" if rows else "-"

    def break_even(self, measure):
        """For each set the first round where `coach` has not used more than `solo`, when later rounds stay as they are.
        None for a set where that never happens."""
        out = []
        for solo, first, later in zip(self.sums("solo", measure), self.sums("coach", measure, (1, 2)),
                                      self.sums("coach", measure, (3, 4, 5))):
            solo, later = solo / 5, later / 3
            out.append(max(3, math.ceil((first - 2 * later) / (solo - later))) if solo > later else None)
        return out

    def summary(self):
        def big(measure, form=short):
            return lambda arm: spread(self.sums(arm, measure), form)
        rows = [
            ("**ผลถูกต้องทั้งไฟล์**", self.right),
            ("**Token โมเดลใหญ่ รวม**", big(lambda row: tokens(row, "big"))),
            ("├ input (ใหม่ + เขียน cache)", big(lambda row: row["big"]["fresh"] + row["big"]["write"])),
            ("├ input (อ่าน cache)", big(lambda row: row["big"]["read"])),
            ("└ output", big(lambda row: row["big"]["out"])),
            ("**Token โมเดลใหญ่ เฉพาะรอบ 3–5**", lambda arm: spread(self.sums(arm, lambda row: tokens(row, "big"), (3, 4, 5)))),
            ("**ค่าใช้จ่ายโมเดลใหญ่** ¹", big(lambda row: price(row, "big"))),
            ("**Token โมเดลเล็ก รวม** (ในเครื่อง)", big(lambda row: tokens(row, "small"))),
            ("├ input (รวม cache)", big(lambda row: tokens(row, "small") - row["small"]["out"])),
            ("└ output", big(lambda row: row["small"]["out"])),
            ("**เวลารวม**", big(lambda row: row["sec"], clock)),
            ("**เวลาเฉพาะรอบ 3–5**", lambda arm: spread(self.sums(arm, lambda row: row["sec"], (3, 4, 5)), clock)),
        ]
        lines = [f"| รวม 5 รอบ | {' | '.join(ARMS[arm] for arm in MAIN)} |", "|---|---:|---:|"]
        return lines + [f"| {name} | {' | '.join(value(arm) for arm in MAIN)} |" for name, value in rows]

    def alone(self):
        """The small model with and without a plan, for the same data."""
        lines = ["| ชุด/รอบ | โมเดลเล็กลำพัง | โมเดลเล็ก + แผน + เครื่องมือ | ต่างกัน | Token โมเดลเล็ก |", "|---|---|---|---:|---:|"]
        for row in self.pick("alone"):
            if row["round"] < 3:
                continue  # `coach` is still learning, so there is nothing to compare
            other = self.one(row["set"], "coach", row["round"])
            lines.append(f"| {row['set']}/{row['round']} | {self.result(row)} | {self.result(other)} | {self.times(row, other)} "
                         f"| {short(tokens(row, 'small'))} → {short(tokens(other, 'small'))} |")
        return lines if len(lines) > 2 else []

    @staticmethod
    def stopped(row):
        return row["problem"].startswith("timeout")

    def result(self, row):
        return f"{clock(row['sec'])} {'หมดเวลา ' if self.stopped(row) else ''}{'✅' if row['ok'] else '❌'}"

    def times(self, slow, fast):
        """A session that was stopped would have taken longer, so its time is a minimum."""
        ratio = slow["sec"] / fast["sec"]
        return f"{'≥ ' if self.stopped(slow) else ''}{ratio:.0f} เท่า" if ratio >= 10 else f"{ratio:.1f} เท่า"

    def by_round(self):
        doing = {1: "ใหญ่เรียนรู้และทำ", 2: "ใหญ่วางแผน เล็กทำ", 3: "เล็กทำเอง", 4: "เล็กทำเอง", 5: "เล็กทำเอง"}
        lines = ["| รอบ | ใครทำใน B | ถูก A · B · C | Token ใหญ่ A | Token ใหญ่ B | Token เล็ก B | เวลา A | เวลา B |",
                 "|---|---|---|---:|---:|---:|---:|---:|"]
        for number in range(1, 6):
            def middle(arm, who, number=number):
                return spread([tokens(row, who) for row in self.pick(arm, number)])
            lines.append(f"| {number} | {doing[number]} | {' · '.join(self.right(arm, number) for arm in ARMS)} | {middle('solo', 'big')} "
                         f"| {middle('coach', 'big')} | {middle('coach', 'small')} | "
                         f"{' | '.join(spread([row['sec'] for row in self.pick(arm, number)], clock) for arm in MAIN)} |")
        return lines

    def verdict(self):
        """The sentences that depend on the numbers, so they can never say more than the numbers do."""
        out = []
        for name, measure in (("Token", lambda row: tokens(row, "big")), ("ค่าใช้จ่าย", lambda row: price(row, "big"))):
            ratio = [coach / solo for solo, coach in zip(self.sums("solo", measure), self.sums("coach", measure))]
            points = self.break_even(measure)
            when = f"คุ้มทุนราวรอบที่ **{spread(points, lambda value: f'{value:.0f}')}**" if None not in points else "ไม่คุ้มทุนในทุกชุด"
            out.append(f"- **{name} โมเดลใหญ่ใน 5 รอบ:** B ใช้ {spread(ratio, lambda value: f'{value:.1f}')} เท่าของ A · {when}")
        late = [solo / coach for solo, coach in zip(self.sums("solo", lambda row: row["sec"], (3, 4, 5)),
                                                  self.sums("coach", lambda row: row["sec"], (3, 4, 5)))]
        out.append(f"- **ความเร็วรอบ 3–5:** โมเดลเล็กที่มีแผนเร็วเป็น {spread(late, lambda value: f'{value:.1f}')} เท่าของโมเดลใหญ่ทำเอง")
        return out

    def shortcut_part(self):
        """Round 2 with the full plan and with the shortcut, for the same lab, tool and data."""
        sets = [item for item in self.sets if (item, 2) in self.shortcut]
        if not sets:
            return []
        old, new = ([self.one(item, "coach", 2) for item in sets], [self.shortcut[item, 2] for item in sets])
        later = [row for (item, number), row in self.shortcut.items() if number > 2]

        def line(name, measure, form=short):
            return f"| {name} | {' | '.join(spread([measure(row) for row in rows], form) for rows in (old, new))} |"
        points = []
        for item, row in zip(sets, new):
            solo = sum(tokens(other, "big") for other in self.pick("solo") if other["set"] == item) / 5
            points.append(max(3, math.ceil((tokens(self.one(item, "coach", 1), "big") + tokens(row, "big")) / solo)))
        return [
            "**ตั้งแต่ 0.8.0: รอบ 2 ใช้ทางลัด `lab handover`**", "",
            "| เฉพาะรอบ 2 (วางแผน สอบ และทำ) | แผนเต็ม (0.7.0) | ทางลัด (0.8.0) |", "|---|---:|---:|",
            f"| **ผลถูกต้องทั้งไฟล์** | {sum(row['ok'] for row in old)}/{len(old)} | {sum(row['ok'] for row in new)}/{len(new)} |",
            line("**Token โมเดลใหญ่**", lambda row: tokens(row, "big")),
            line("**ค่าใช้จ่ายโมเดลใหญ่** ¹", lambda row: price(row, "big")),
            line("**Token โมเดลเล็ก**", lambda row: tokens(row, "small")),
            line("**เวลา**", lambda row: row["sec"], clock), "",
            f"<sub>ค่ากลางจาก {len(sets)} ชุด ใช้ lab เครื่องมือ และข้อมูลเดิมของ B ทำใหม่เฉพาะรอบ 2 และรอบ 3 "
            f"(รอบ 3 ถูก {sum(row['ok'] for row in later)}/{len(later)} โดยไม่ใช้โมเดลใหญ่) · ถ้ารวมกับรอบ 1 เดิม จุดคุ้มทุนตาม token "
            f"<b>คาดว่า</b>เร็วขึ้นเป็นรอบที่ {spread(points, lambda value: f'{value:.0f}')} เป็นการคำนวณ ยังไม่ได้วัดครบ 5 รอบ</sub>", ""]

    def names(self):
        return f"{self.about['big']} กับ {self.about['small']}"

    def small_print(self):
        return (f"<sub>ค่ากลางจาก {len(self.sets)} ชุด (ต่ำสุด–สูงสุด) · {self.names()} · {self.about['date']} · kit {self.about['kit']} · "
                "¹ คิดเป็น input token ใหม่ ตามอัตราส่วนราคา: เขียน cache ×1.25, อ่าน cache ×0.1, output ×5</sub>")

    def small_alone(self):
        rows = self.pick("alone")
        if not self.alone():
            return []
        return ["**โมเดลเล็กตัวเดิม ข้อมูลเดียวกัน ต่างกันที่มีแผนกับเครื่องมือหรือไม่**", "", *self.alone(), "",
                f"<sub>โมเดลเล็กลำพังวัดได้ {len(rows)} รอบจาก {len({row['set'] for row in rows})} ชุด ถูก {self.right('alone')} "
                "จึงเป็นสัญญาณเบื้องต้น ไม่ใช่ค่าเฉลี่ย · หมดเวลาที่ 30 นาที</sub>", ""]

    def block(self):
        return "\n".join([START, "", "![กราฟผล benchmark](examples/benchmark/chart.svg)", "", *self.summary(), "", self.small_print(), "",
                          *self.verdict(), "", *self.shortcut_part(), *self.small_alone(), END])

    def page(self):
        bad = [f"- ชุด {row['set']} {ARMS[row['arm']]} รอบ {row['round']}: ถูก {row['right']}/{row['of']} — {row['problem'] or '-'}"
               for row in self.rows if not row["ok"]]
        fails = [sum(self.sums("coach", lambda row: row.get("failed_attempts", 0), part)) for part in ((1, 2), (3, 4, 5))]
        notes = (SAVED / "notes.md").read_text(encoding="utf-8").strip() if (SAVED / "notes.md").is_file() else ""
        return "\n".join([
            "# ผล benchmark", "", f"{self.names()} · {len(self.sets)} ชุด · {self.about['date']} · kit {self.about['kit']} · "
            f"{self.about['opencode']}", "", "ไฟล์นี้สร้างจาก `results/` ด้วย `python report.py build` ห้ามแก้มือ", "",
            "![กราฟ](chart.svg)", "", "## รวม 5 รอบ", "", *self.summary(), "", self.small_print(), "", *self.verdict(), "",
            *self.shortcut_part(), *self.small_alone(), "## แยกรอบ", "", *self.by_round(), "",
            f"Attempt ของโมเดลเล็กใน B ที่ไม่ผ่านตัวตรวจ รวมทุกชุด ไม่รวมการซ้อมในสำเนา: รอบ 1–2 = {fails[0]}, รอบ 3–5 = {fails[1]}", "",
            "## รอบที่ผิด", "", *(bad or ["ไม่มี"]), "", *([notes, ""] if notes else [])])

    # ---------- chart ----------

    def chart(self):
        """Left: tokens of the big model, measured and projected. Right: the small model with and without a plan."""
        wide, high, top, base = 940, 400, 96, 318
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide} {high}" role="img" '
               'font-family="Segoe UI, Leelawadee UI, Noto Sans Thai, Tahoma, sans-serif">',
               f'<rect width="{wide}" height="{high}" rx="14" fill="#0f172a"/>']

        def text(x, y, words, size=13, color="#cbd5e1", anchor="start", weight="400"):
            out.append(f'<text x="{x:.0f}" y="{y:.0f}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
                       f'font-weight="{weight}">{words}</text>')

        def key(x, arm, words):
            out.append(f'<rect x="{x}" y="{high - 32}" width="12" height="12" rx="3" fill="{COLORS[arm]}"/>')
            text(x + 18, high - 22, words, 12)

        def measure(row):
            return tokens(row, "big")

        left, right = 66, 470
        points = [point for point in self.break_even(measure) if point]
        last = min(60, max([10, *(point + 4 for point in points)]))
        lines = {}
        for arm in MAIN:
            each = [median([self.sums(arm, measure, (number,))[item] for item in range(len(self.sets))]) for number in range(1, 6)]
            total = median(self.sums(arm, measure))
            # The steps are scaled, so that round 5 is the same number as in the table.
            steps = [sum(each[:number]) * total / (sum(each) or 1) for number in range(1, 6)]
            later = total / 5 if arm == "solo" else median(self.sums(arm, measure, (3, 4, 5))) / 3
            lines[arm] = [0, *steps, *(total + later * (number - 5) for number in range(6, last + 1))]
        most = max(max(line) for line in lines.values()) * 1.04
        unit = 10 ** math.floor(math.log10(most / 4))
        limit = 4 * unit * next(size for size in (1, 1.5, 2, 2.5, 3, 4, 5, 7.5, 10) if 4 * unit * size >= most)
        text(left, 38, "Token โมเดลใหญ่ สะสม", 17, "#f8fafc", weight="600")
        text(left, 60, "เส้นทึบ = วัดจริง 5 รอบ · เส้นประ = คาดการณ์ถ้าทำต่อแบบเดิม", 12, "#94a3b8")
        for step in range(5):
            y = base - (base - top) * step / 4
            out.append(f'<line x1="{left}" y1="{y:.0f}" x2="{right}" y2="{y:.0f}" stroke="#334155" stroke-width="1"/>')
            text(left - 8, y + 4, short(limit * step / 4), 11, "#94a3b8", "end")

        def place(number, value):
            return f"{left + (right - left) * number / last:.1f},{base - (base - top) * value / limit:.1f}"
        for number in range(5, last + 1, 5):
            text(left + (right - left) * number / last, base + 20, number, 12, anchor="middle")
        text((left + right) / 2, base + 38, "จำนวนรอบที่ทำงานซ้ำ", 12, "#94a3b8", "middle")
        for arm, line in lines.items():
            for part, dash in ((range(6), ""), (range(5, last + 1), ' stroke-dasharray="5 6" opacity=".75"')):
                out.append(f'<polyline points="{" ".join(place(number, line[number]) for number in part)}" fill="none" '
                           f'stroke="{COLORS[arm]}" stroke-width="3" stroke-linejoin="round"{dash}/>')
        cross = next((number for number in range(3, last + 1) if lines["coach"][number] <= lines["solo"][number]), None)
        if cross:
            x, y = place(cross, lines["solo"][cross]).split(",")
            out.append(f'<circle cx="{x}" cy="{y}" r="7" fill="none" stroke="#f8fafc" stroke-width="2"/>')
            text(float(x), float(y) - 16, f"คุ้มทุนรอบที่ {min(points)}–{max(points)}" if len(set(points)) > 1 else f"คุ้มทุนรอบที่ {cross}", 13, "#f8fafc", "middle", "600")
        key(left, "solo", "A: โมเดลใหญ่ทำเอง")
        key(left + 170, "coach", "B: พี่สอนน้อง")

        left, right = 530, 900
        rows = [row for row in self.pick("alone") if row["round"] > 2]
        if not rows:
            return "\n".join([*out, "</svg>", ""])
        text(left, 38, "โมเดลเล็กตัวเดิม ข้อมูลเดียวกัน", 17, "#f8fafc", weight="600")
        text(left, 60, "เวลาต่อรอบ (นาที:วินาที) · สั้นกว่าดีกว่า", 12, "#94a3b8")
        pairs = [(row, self.one(row["set"], "coach", row["round"])) for row in rows][:3]
        limit = max([item["sec"] for pair in pairs for item in pair if not self.stopped(item)] or [60]) * 1.5
        for index, pair in enumerate(pairs):
            y = top + 8 + index * 104
            text(left, y, f"ชุด {pair[0]['set']} รอบ {pair[0]['round']}", 13, "#94a3b8")
            for line, item in enumerate(pair):
                size, height = (right - left) * min(1, item["sec"] / limit), y + 10 + line * 34
                out.append(f'<rect x="{left}" y="{height:.0f}" width="{size:.0f}" height="26" rx="4" fill="{COLORS[item["arm"]]}"/>')
                words = f"{clock(item['sec'])} {'ผลถูก' if item['ok'] else 'หมดเวลา ผลผิด' if self.stopped(item) else 'ผลผิด'}"
                if item["sec"] > limit:  # the bar would leave the picture, so it is cut and marked
                    cut = left + size * .72
                    out.append(f'<path d="M{cut:.0f} {height + 30:.0f} l8 -34 h8 l-8 34 z" fill="#0f172a"/>')
                    text(left + 10, height + 18, words, 13, "#0f172a", weight="600")
                elif size > 170:
                    text(left + 10, height + 18, words, 13, "#0f172a", weight="600")
                else:
                    text(left + size + 8, height + 18, words, 13, "#f8fafc")
        key(left, "alone", "ทำลำพัง")
        key(left + 110, "coach", "มีแผนกับเครื่องมือ")
        return "\n".join([*out, "</svg>", ""])


def with_block(readme, block):
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise SystemExit("README.md needs exactly one benchmark:start and one benchmark:end line")
    before, rest = readme.split(START)
    return before + block + rest.split(END)[1]


def save(path, text):
    path.write_text(text, encoding="utf-8", newline="\n")
    print("wrote", path)


def build():
    report = Report(*load(SAVED), load_shortcut(SAVED))
    save(HERE / "chart.svg", report.chart())
    save(HERE / "RESULTS.md", report.page())
    save(README, with_block(README.read_text(encoding="utf-8"), report.block()))


def bring_in(folder):
    """Copy results without the names of servers and folders."""
    about, rows = load(folder)
    for key in ("big", "small"):
        about[key] = about[key].split("/", 1)[-1]
    for row in rows:
        row["problem"] = re.sub(r"[A-Za-z]:[\\/][^\s;]+|/(?:home|Users)/[^\s;]+", "<path>", row["problem"])
    SAVED.mkdir(exist_ok=True)
    save(SAVED / "about.json", json.dumps(about, indent=2, ensure_ascii=False) + "\n")
    save(SAVED / "results.jsonl", "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    action, folder = (sys.argv[1:] + ["", ""])[:2]
    if action == "build" and not folder:
        build()
    elif action == "import" and folder:
        bring_in(folder)
        build()
    elif action == "show" and folder:
        print(Report(*load(folder)).page())
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

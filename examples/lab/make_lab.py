"""Create the lab plan, its project and the bench variants. Usage: make_lab.py <folder>"""
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()


def write(name, text, encoding="utf-8"):
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding, newline="\n")


F = "```"
CSV = 'shot,frames,fps,status\nsh010,"1,200",24, Done \n\nsh020,48,24,wip\nsh030,100,25,DONE\nsh020,96,24,Done\nsh040,50,25,Wip\n\nsh050,30,30, hold\n'

write("project/data/shots.csv", CSV)
write("project/data/crew.txt", "สมชาย\nอารี\nมานะ\nสมชาย\n", "cp874")
write("project/tools/timecode.py", '''"""Timecode helpers. Format is HH:MM:SS:FF."""


def to_timecode(frames, fps):
    seconds = frames // fps
    return f"{seconds // 3600:02d}:{seconds // 60:02d}:{seconds % 60:02d}:{frames % fps:02d}"


def to_frames(timecode, fps):
    h, m, s, f = (int(part) for part in timecode.split(":"))
    return (h * 3600 + m * 60 + s) * fps


def overlap(a, b):
    """Frames shared by two inclusive ranges (start, end)."""
    return min(a[1], b[1]) - max(a[0], b[0])
''')
write("project/checks/check_summary.py", '''import json
want = {"done": {"count": 3, "seconds": 58.0}, "hold": {"count": 1, "seconds": 1.0}, "wip": {"count": 1, "seconds": 2.0}}
got = json.load(open("out/summary.json", encoding="utf-8"))
print("SUMMARY OK" if got == want else f"WRONG got {got} want {want}")
''')
write("project/checks/check_timecode.py", '''import sys
sys.path.insert(0, "tools")
from timecode import overlap, to_frames, to_timecode
cases = [(to_timecode(90000, 24), "01:02:30:00"), (to_timecode(49, 24), "00:00:02:01"),
         (to_frames("00:00:02:01", 24), 49), (overlap((1, 10), (5, 20)), 6), (overlap((1, 5), (8, 9)), 0)]
bad = [f"got {got!r} want {want!r}" for got, want in cases if got != want]
print("TIMECODE OK" if not bad else "WRONG " + "; ".join(bad))
''')
write("project/checks/check_poster.py", '''import re
import xml.etree.ElementTree as ET
text = open("out/poster.svg", encoding="utf-8").read()
root = ET.fromstring(text)
bad = []
if root.get("viewBox") != "0 0 1080 1350": bad.append("viewBox must be 0 0 1080 1350")
words = " ".join(" ".join(root.itertext()).split())
if "NIGHT SHIFT" not in words: bad.append("title NIGHT SHIFT is missing")
colors = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\\b", text)}
if not colors <= {"#0b1026", "#f4e9cd", "#ff7a3d"}: bad.append(f"colours outside the palette: {sorted(colors)}")
if len(colors) < 2: bad.append("use at least 2 palette colours")
if re.search(r"<(image|script|linearGradient|radialGradient)", text): bad.append("image, script and gradients are not allowed")
shapes = len(re.findall(r"<(?:path|circle|rect|polygon|line|ellipse|polyline)\\b", text))
if not 5 <= shapes <= 60: bad.append(f"{shapes} shapes, need 5 to 60")
print("POSTER OK" if not bad else "WRONG " + "; ".join(bad))
''')

HEAD_1 = "## P0.1 สร้าง out/summary.json\n\nชนิด: transform\nรูปแบบ: {style}\nเวลาคาด: 30\nแก้ไขได้: `tools/summary.py`, `out/*`\n\n"
TAIL_1 = f'''
รัน:
{F}text
python tools/summary.py data/shots.csv out/summary.json
{F}

ตรวจ:
{F}text
python checks/check_summary.py
{F}

ต้องได้: `SUMMARY OK`

ถ้าไม่ผ่าน:
1. ค่าไม่ตรง: เทียบ got กับ want แล้วแก้เฉพาะ tools/summary.py
'''
STEPS_1 = '''ทำ:
1. สร้าง tools/summary.py รับ 2 argument: ไฟล์ CSV เข้า และไฟล์ JSON ออก
2. อ่านคอลัมน์ shot, frames, fps, status และข้ามบรรทัดว่าง
3. frames อาจมีลูกน้ำ เช่น "1,200" ให้ลบลูกน้ำก่อนแปลงเป็นเลข
4. status ให้ตัดช่องว่างหน้าหลังและแปลงเป็นตัวพิมพ์เล็ก
5. ถ้า shot ซ้ำ ให้ใช้บรรทัดหลังสุด
6. รวมตาม status เป็น {"<status>": {"count": จำนวน shot, "seconds": ผลรวม frames/fps ปัดทศนิยม 2 ตำแหน่ง}}
7. เขียน JSON แบบ utf-8 และสร้างโฟลเดอร์ปลายทางถ้ายังไม่มี
'''
SKELETON_1 = f'''ทำ:
1. สร้าง tools/summary.py จากโครงนี้ แล้วเติมเฉพาะส่วน TODO
2. รันคำสั่งรัน แล้วรันคำสั่งตรวจ

{F}python
import csv, json, sys
from pathlib import Path

source, target = Path(sys.argv[1]), Path(sys.argv[2])
shots = {{}}
with open(source, encoding="utf-8", newline="") as file:
    for row in csv.DictReader(file):  # skips blank lines
        shots[row["shot"].strip()] = row  # the last duplicate wins
summary = {{}}
for row in shots.values():
    # TODO: status = strip + lower; frames = remove "," then int; add 1 to count, add frames/fps to seconds
    pass
# TODO: round every seconds to 2 decimals
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(summary, indent=2), encoding="utf-8")
{F}
'''
SCRIPT_1 = '''ทำ:
1. tools/summary.py เขียนเสร็จแล้ว ห้ามเขียนใหม่ ไม่ต้องเปิดอ่าน
2. รันคำสั่งรัน แล้วรันคำสั่งตรวจ
'''
FULL_1 = '''import csv, json, sys
from pathlib import Path

source, target = Path(sys.argv[1]), Path(sys.argv[2])
shots = {}
with open(source, encoding="utf-8", newline="") as file:
    for row in csv.DictReader(file):
        shots[row["shot"].strip()] = row
summary = {}
for row in shots.values():
    item = summary.setdefault(row["status"].strip().lower(), {"count": 0, "seconds": 0.0})
    item["count"] += 1
    item["seconds"] += int(row["frames"].replace(",", "")) / int(row["fps"])
for item in summary.values():
    item["seconds"] = round(item["seconds"], 2)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(summary, indent=2), encoding="utf-8")
'''
HEAD_2 = "## P0.2 แก้ tools/timecode.py\n\nชนิด: code\nรูปแบบ: {style}\nเวลาคาด: 30\nแก้ไขได้: `tools/timecode.py`\n\n"
TAIL_2 = f'''
ตรวจ:
{F}text
python checks/check_timecode.py
{F}

ต้องได้: `TIMECODE OK`

ถ้าไม่ผ่าน:
1. ค่าไม่ตรง: แก้ฟังก์ชันที่ให้ค่าผิดใน tools/timecode.py ห้ามแก้ไฟล์ใน checks/
'''
STEPS_2 = '''ทำ:
1. รันคำสั่งตรวจ แล้วดูว่าฟังก์ชันไหนให้ค่าผิด
2. แก้ to_timecode, to_frames, overlap ใน tools/timecode.py ให้ถูกตาม docstring
3. overlap ของช่วงที่ไม่ทับกันต้องได้ 0
'''
SKELETON_2 = '''ทำ:
1. ใน to_timecode: เลขนาทีต้องเป็นเศษจาก 60 หลังหารวินาทีด้วย 60
2. ใน to_frames: ผลลัพธ์ต้องบวก f ด้วย
3. ใน overlap: ช่วงรวมปลายทั้งสองข้าง ต้องบวก 1 และค่าต่ำสุดคือ 0
'''
SCRIPT_2 = f'''ทำ:
1. แทนที่ 3 บรรทัดใน tools/timecode.py ตามนี้ แล้วรันคำสั่งตรวจ

{F}python
# to_timecode: the return line
return f"{{seconds // 3600:02d}}:{{seconds // 60 % 60:02d}}:{{seconds % 60:02d}}:{{frames % fps:02d}}"
# to_frames: the return line
return (h * 3600 + m * 60 + s) * fps + f
# overlap: the return line
return max(0, min(a[1], b[1]) - max(a[0], b[0]) + 1)
{F}
'''
for style, body in (("steps", STEPS_1), ("skeleton", SKELETON_1), ("script", SCRIPT_1)):
    write(f"bench1/{style}.md", HEAD_1.format(style=style) + body + TAIL_1)
write("bench1/script/tools/summary.py", FULL_1)
write("bench1/verify.py", '''import json, subprocess, sys, tempfile
from pathlib import Path
with tempfile.TemporaryDirectory() as temp:
    a, b = Path(temp) / "in.csv", Path(temp) / "x" / "out.json"
    a.write_text('shot,frames,fps,status\\nA,"2,400",24,WIP\\n\\nB,10,30, wip\\nA,24,24,Final \\nC,1,3,final\\n', encoding="utf-8")
    subprocess.run([sys.executable, "tools/summary.py", str(a), str(b)], check=True)
    got = json.loads(b.read_text(encoding="utf-8"))
want = {"final": {"count": 2, "seconds": 1.33}, "wip": {"count": 1, "seconds": 0.33}}
assert got == want, got
''')
for style, body in (("steps", STEPS_2), ("skeleton", SKELETON_2), ("script", SCRIPT_2)):
    write(f"bench2/{style}.md", HEAD_2.format(style=style) + body + TAIL_2)
write("bench2/verify.py", '''import sys
sys.path.insert(0, "tools")
from timecode import overlap, to_frames, to_timecode
for fps in (24, 25, 30):
    for n in range(0, 400000, 997):
        assert to_frames(to_timecode(n, fps), fps) == n, (n, fps)
assert to_timecode(3600 * 25 * 2, 25) == "02:00:00:00"
assert overlap((1, 10), (10, 20)) == 1 and overlap((5, 6), (1, 100)) == 2 and overlap((9, 9), (1, 2)) == 0
''')

TASK_3 = f'''## P0.3 สร้าง out/crew.json

ชนิด: transform
รูปแบบ: steps
เวลาคาด: 20
แก้ไขได้: `tools/crew.py`, `out/*`

ทำ:
1. สร้าง tools/crew.py ที่อ่าน data/crew.txt แบบ utf-8 แล้วเขียน out/crew.json เป็น JSON list ของชื่อที่ไม่ซ้ำ ตามลำดับเดิม
2. รันคำสั่งรัน แล้วรันคำสั่งตรวจ

รัน:
{F}text
python tools/crew.py
{F}

ตรวจ:
{F}text
python tools/crew.py; python -c "import json; print(json.load(open('out/crew.json', encoding='utf-8')) == ['สมชาย', 'อารี', 'มานะ'])"
{F}

ต้องได้: `True`

ถ้าไม่ผ่าน:
1. อ่าน error แล้วแก้เฉพาะ tools/crew.py
'''
TASK_4 = f'''## P0.4 สร้างโปสเตอร์ out/poster.svg

ชนิด: creative
รูปแบบ: skeleton
เวลาคาด: 40
แก้ไขได้: `out/*`

ทำ:
1. เขียน out/poster.svg จากโครงนี้ แทนที่บรรทัด IDEA ด้วยรูปทรง 6 ถึง 12 ชิ้นตามไอเดียที่เลือกแล้ว
2. รันคำสั่งตรวจ แล้วจบงานทันที ไม่ต้องร่างหลายแบบ

{F}xml
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1350">
  <rect width="1080" height="1350" fill="#0b1026"/>
  [IDEA: polygon, circle, rect, path. x 0-1080, y 0-1090. fill="#f4e9cd" or fill="#ff7a3d"]
  <text x="540" y="1250" font-family="sans-serif" font-size="110" font-weight="700" text-anchor="middle" fill="#f4e9cd">NIGHT SHIFT</text>
</svg>
{F}

ตรวจ:
{F}text
python checks/check_poster.py
{F}

ต้องได้: `POSTER OK`

ถ้าไม่ผ่าน:
1. อ่านข้อความหลัง WRONG แล้วแก้เฉพาะจุดนั้น
'''
write("plan/steps/P0.md", "# P0 — ห้องทดลอง\n\nคำสั่งทั้งหมดรันจาก root ของโปรเจกต์\n\n" + HEAD_1.format(style="skeleton")
      + SKELETON_1 + TAIL_1 + "\n" + HEAD_2.format(style="skeleton") + SKELETON_2 + TAIL_2 + "\n" + TASK_3 + "\n" + TASK_4)
write("plan/steps/P0.4.creative.json", json.dumps({
    "brief": "Poster for NIGHT SHIFT, an animated short about a lonely lighthouse keeper who repairs fallen stars.",
    "locked": ["Colours: only #0b1026, #f4e9cd, #ff7a3d", "The title NIGHT SHIFT must be easy to read", "Flat shapes only"],
    "banned": ["gradient", "photo", "neon"],
    "options": {"layout": {"diagonal": 2, "vertical": 2, "centered": 1}, "focus": {"lighthouse": 1, "star": 2, "keeper": 1}},
    "rules": [{"if": {"layout": "diagonal"}, "then": "One strong diagonal shape runs from a bottom corner to the opposite top corner"},
              {"if": {"layout": "vertical"}, "then": "One tall shape fills at least 60 percent of the height"},
              {"if": {"layout": "centered"}, "then": "Leave at least 200 units of empty space on every side"},
              {"if": {"focus": "star"}, "then": "Only the star uses #ff7a3d"}],
    "default": {"idea": "A tall lighthouse holds a single fallen star at its top.", "layout": "vertical", "focus": "star"}},
    ensure_ascii=False, indent=2))
write("plan/playbook.json", json.dumps({"tasks": {"P0.3": {
    "fixes": [{"when": "UnicodeDecodeError|codec can't decode", "check": "the encoding in tools/crew.py",
               "fix": "data/crew.txt is cp874, not utf-8. Read it with encoding='cp874'. Keep the output utf-8."}],
    "fallback": "Read the bytes, decode them with cp874, split the lines, drop duplicates, write JSON."}}}, indent=2))
write("plan/CONTEXT.md", "# CONTEXT\n\nLab for local_llm.py. data/crew.txt is cp874 on purpose.\n")
write("plan/STATE.md", """# STATE — lab

**โหมด:** AUTOPILOT
**TASK ถัดไป:** P0.1

## 1. วิธีทำงาน

สคริปต์เป็นผู้ติ๊กสถานะ

## 2. กฎเหล็ก

- R1 ห้ามแก้ไฟล์ใน data/ และ checks/ ให้แก้เฉพาะไฟล์ที่ task อนุญาต

## 3. รายการงาน

| สถานะ | Task | งาน | ผลที่ต้องมี |
|---|---|---|---|
| [ ] | P0.1 | สรุป shot | out/summary.json |
| [ ] | P0.2 | แก้ timecode | tools/timecode.py |
| [ ] | P0.3 | รายชื่อทีม | out/crew.json |
| [ ] | P0.4 | โปสเตอร์ | out/poster.svg |

## 4. ค่าคงที่ (ห้ามแก้)

| ชื่อ | ค่า |
|---|---|

## 5. บันทึก

| วันที่ เวลา | Task | ผล | หมายเหตุ |
|---|---|---|---|
""")
print("lab created", ROOT)

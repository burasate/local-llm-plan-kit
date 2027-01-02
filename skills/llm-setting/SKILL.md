---
name: llm-setting
metadata:
  opencode/autoinvoke: false # starts only when the user calls it
description: Show or change the settings of the local LLM plan kit - help level, time limits, attempts and token budgets - for the user or for one project folder. Started by the user with /llm-setting.
---

# llm-setting

`TOOL` = `../llm-worker/scripts/local_llm.py` นับจากโฟลเดอร์ของสกิลนี้ ใช้ path เต็ม
รันทุกคำสั่งเป็น `python -X utf8 TOOL ...` จากโฟลเดอร์งานของผู้ใช้ ตอบด้วยภาษาเดียวกับผู้ใช้

**ตั้งค่าด้วย CLI เท่านั้น** ห้ามแก้ไฟล์ตั้งค่าด้วยมือ ห้ามวางแผนหรือรันงาน

## ขั้นตอน

1. ดูค่าปัจจุบัน: `config list` ในวงเล็บเหลี่ยมคือที่มา (`default`, `user`, `project`)
2. ไม่มีคำสั่งจากผู้ใช้: สรุประดับการช่วยเหลือ ค่าที่ต่างจากค่าเริ่มต้น และตัวอย่างคำสั่ง 3 แบบ แล้วจบ
3. หาค่าที่ต้องเปลี่ยนจาก "อาการและวิธีปรับ" เปลี่ยนให้น้อยที่สุด ปกติครั้งละ 1 ค่า
4. เลือกขอบเขต:
   - ผู้ใช้พูดว่า "โฟลเดอร์นี้", "โปรเจกต์นี้", "งานนี้": `--scope project`
   - ผู้ใช้พูดว่า "ของฉัน", "ทุกงาน", "ทั้งเครื่อง", "ค่าเริ่มต้น": `--scope user`
   - ไม่ได้บอก: ใช้ `project` เพราะกระทบน้อยกว่า และบอกผู้ใช้ว่าเลือกแบบนี้
5. ตั้งค่า แล้วรัน `config validate` และ `config get <ค่า>` เพื่อยืนยัน
6. รายงานสั้นๆ: ค่าเดิม → ค่าใหม่, ขอบเขต, ผลที่จะเห็น และคำสั่งย้อนกลับ (`config unset KEY --scope ...`)

## คำสั่ง

| คำสั่ง | ใช้ทำอะไร |
|---|---|
| `config list` / `config get KEY` | ดูค่าที่ใช้จริงและที่มา |
| `config set KEY VALUE --scope user\|project` | ตั้งค่า |
| `config unset KEY --scope user\|project` | เอาค่าของชั้นนั้นออก กลับไปใช้ชั้นล่าง |
| `config validate` | ตรวจไฟล์ตั้งค่าทั้งสองชั้น |
| `mix show [PLAN]` | ดูระดับ หรือสัดส่วนจริงของแผน |
| `mix set auto\|agentic\|subagent --scope user\|project` | ตั้งระดับ |
| `mix set 50:40:10 --scope user\|project [--level auto]` | ตั้งสัดส่วนเอง ใช้กฎของ `agentic` ถ้าไม่ระบุ `--level` |

อยู่คนละโฟลเดอร์กับงาน ให้เพิ่ม `--dir <โฟลเดอร์งาน>`

ชั้นบนชนะชั้นล่าง: **แผน** (เฉพาะระดับ อยู่ใน `STATE.md`) → **โฟลเดอร์** (`.local_llm/settings.json`) → **ผู้ใช้** (`config.json` ของ `llm-worker`) → ค่าเริ่มต้น

## อาการและวิธีปรับ

| ผู้ใช้อยากได้ หรือเจอ | ปรับ |
|---|---|
| ให้น้องคิดเองมากขึ้น | `mix set subagent` หรือเลื่อนทีละน้อย เช่น `mix set 25:55:20` |
| งานเสี่ยง งานซ้ำ หรือต้องได้ผลเหมือนเดิม | `mix set auto` |
| กลับค่ากลาง | `mix set agentic` |
| timeout บ่อยทั้งที่งานใกล้เสร็จ | `time_limit.factor` 4 → 6 |
| timeout เพราะน้องคิดวน | อย่าเพิ่มเวลา ให้ซอย task หรือเพิ่มคำใบ้ และดู "ลดการคิดวน" ด้านล่าง |
| งาน Maya/UE ที่เปิดโปรแกรมนาน | `time_limit.min_sec` 120 → 300 และ `timeout_sec.check` 300 → 900 |
| พลาดแล้ว `BLOCKED` เร็วไป | `max_attempts` 3 → 4 |
| เสียเวลาลองซ้ำนาน | `max_attempts` 3 → 2 (น้องจะได้คำใบ้แค่ 1 ข้อ) |
| lab หยุดเร็วไป หรือผลแกว่งมาก | `lab.max_rounds` 6 → 10 หรือ `lab.repeat` 3 → 5 |
| lab ช้าเพราะงานแต่ละรอบนาน | `lab.repeat` 3 → 2 (เห็นความแกว่งน้อยลง) |
| สอบนาน | ใช้โหมดเร็วของ `/llm-manager` ก่อน ถ้าใช้โหมดเต็มประจำ ลด `exam.stress_repeat` 3 → 2 |
| ข้อสอบได้ `over budget` | ลดขนาด packet ก่อน ถ้าโมเดลรับได้จริง เพิ่ม `budget.packet_max_tokens` |
| `context reached ... tokens` บ่อย | ซอย task ก่อน ถ้าโมเดลมี context ใหญ่ เพิ่ม `budget.work_warn_tokens` |
| ใช้โมเดลอื่นเฉพาะโฟลเดอร์นี้ | `config set model provider/model --scope project` (ต้องอยู่ใน `allowed_models`) |
| เปลี่ยนโมเดลหลัก | `python install.py --model provider/model` ใน repo ของชุดนี้ |

### ลดการคิดวน

ต้องเพิ่ม variant ใน `opencode.json(c)` ซึ่งเป็นไฟล์ของผู้ใช้ **ห้ามเปิดหรือแก้เองก่อนได้รับอนุญาต** เพราะอาจมี API key ให้แสดงข้อความนี้แล้วถาม:

```jsonc
"variants": [{ "id": "low", "settings": { "reasoningEffort": "low" } }]
```

จากนั้นรัน `python install.py --model "provider/model#low"` ใน repo ของชุดนี้

## สิ่งที่ตั้งระดับโฟลเดอร์ไม่ได้

`allowed_models`, `agents`, `ledger_dir`, `ignore_dirs`, `min_evidence` และ `exam.pass_percent`
เพราะไฟล์ตั้งค่าของโฟลเดอร์อาจมากับ repo ที่โหลดมา และใช้ลดการป้องกันได้ ถ้าผู้ใช้ขอ ให้อธิบายเหตุผลนี้และเสนอระดับผู้ใช้

## ผลต่อแผนที่ล็อกแล้ว

- เวลา จำนวนรอบ และงบ token มีผลทันทีกับ task ถัดไป
- ระดับไม่เปลี่ยนแผนที่เขียนแล้ว ถ้าอยากเปลี่ยนแผนเดิม ต้องให้ `/llm-manager` ปรับ task สอบ และล็อกใหม่

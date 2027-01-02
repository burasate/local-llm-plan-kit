---
name: llm-worker
metadata:
  opencode/autoinvoke: false # starts only when the user calls it
description: Let the small local model carry out a sealed STATE.md plan, while a script checks every task. Started by the user with /llm-worker.
---

# llm-worker

`TOOL` = `scripts/local_llm.py` ในโฟลเดอร์ของสกิลนี้ ใช้ path เต็ม
`PLAN` = โฟลเดอร์ที่มี `STATE.md`

ถ้าคุณคือ agent `local-runner` ข้ามไปหัวข้อ **สำหรับ local-runner** นอกนั้นทำตามหัวข้อถัดไป

## ส่งแผนให้โมเดลเล็กทำ

คุณเป็นโค้ช คนสั่งและคนรายงาน **ห้ามทำ task เอง** แม้จะทำได้เร็วกว่า

1. หา `PLAN`: ใช้โฟลเดอร์ที่ผู้ใช้บอก หรือแผนที่เพิ่งล็อกใน session นี้ ถ้าไม่มี ให้หา `STATE.md` ในโปรเจกต์ที่มี `.local_llm/plan.lock.json` อยู่ข้างกัน แล้วดูด้วย `status`
   - เหลืองานอยู่แผนเดียว: ใช้แผนนั้น
   - เหลือหลายแผน: ถามผู้ใช้ครั้งเดียว
   - ไม่มีเลย: บอกให้ผู้ใช้เรียก `/llm-manager` ก่อน แล้วหยุด ห้ามวางแผนเอง
   - ผู้ใช้มีข้อมูลชุดใหม่สำหรับแผนที่ทำจบแล้ว ("ทำซ้ำ", "ชุดใหม่", "repeat"): ให้ข้อมูลใหม่อยู่ที่เดิมตามแผน แล้วรัน `python -X utf8 TOOL repeat PLAN` ก่อน ไม่ต้องวางแผนหรือสอบใหม่
2. รัน `python -X utf8 TOOL work PLAN --all`
3. ดูผล:
   - exit 0: รัน `report PLAN` เปิดดูผลงานจริงบนดิสก์อย่างน้อย 1 task ต่อ phase (ตรวจเนื้อหา/ความสมบูรณ์จริง ไม่ดูแค่ชื่อไฟล์ และเช็กว่ามีไฟล์แปลกปลอมถูกย้ายเข้า `.local_llm/quarantine/` หรือไม่) แล้วรายงาน
   - `BLOCKED`: ถ้าคุณคือ Claude, Codex/GPT หรือ Gemini ให้ซ่อมตาม "ขั้น 8" ใน `../llm-manager/SKILL.md` โดยช่วยด้วยคำใบ้ก่อน (`../llm-manager/references/coaching.md`) ถ้าเป็นโมเดลอื่น ให้รายงาน `BLOCKED.md` แล้วหยุด
   - `ERROR`: รายงานข้อความจริงแล้วหยุด

รายงานสั้นๆ: ผ่านกี่ task, เวลาที่ใช้, ไฟล์ผลงาน, และงาน `[~]` ที่รอผู้ใช้ตัดสิน

## สำหรับ local-runner

ทำซ้ำจนจบ:

1. รัน `python -X utf8 TOOL next PLAN`
2. ทำ task ที่แสดง หัวข้อ "Your role in this task" บอกว่าตัดสินใจเองได้แค่ไหน ถ้าไม่มีหัวข้อนี้ ให้ทำทีละข้อตามลำดับ (ต้องเขียนหรืออัปเดตไฟล์ผลงานใน `แก้ไขได้` จริง ห้ามทิ้งไฟล์เก่าค้างไว้เฉยๆ)
3. คัดลอกคำสั่ง `done` ที่ท้ายผลของ `next` ไปรัน
4. ได้ `PASS` หรือข้อความ `Rewound to ... Run: next`: กลับไปข้อ 1
5. ได้ `FAIL`: ทำตาม "What to do now" แล้วรัน `done` เดิม เพิ่ม `--note "สาเหตุและวิธีแก้"`
6. ได้ `BLOCKED`, `ERROR` หรือ `ALL TASKS DONE`: หยุดและรายงานข้อความนั้น

ห้าม:

- ห้ามแก้ `STATE.md`, `CONTEXT.md`, `steps/` สคริปต์เป็นผู้ติ๊กสถานะ
- ห้ามอ่านทั้งแผน `next` ให้ข้อมูลครบแล้ว
- ห้ามเดาข้อเท็จจริง, path หรือ flag ส่วนค่าหรือวิธีที่ task ให้เลือกเอง ให้วัดจากข้อมูลจริงก่อนเลือก
- ห้ามแก้ไฟล์ที่ไม่อยู่ในบรรทัด "แก้ไขได้"
- ห้ามบอกเวลาเอง สคริปต์จับเวลาให้
- ห้ามรันคำสั่งอื่นของ TOOL นอกจาก `next` และ `done`

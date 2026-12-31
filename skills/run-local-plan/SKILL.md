---
name: run-local-plan
metadata:
  opencode/autoinvoke: false # only the local-runner agent loads this, by its ID
description: Execute a sealed STATE.md plan one task at a time on a small local model. For the local-runner agent only. Flagship models use plan-for-local instead.
---

# run-local-plan

สำหรับโมเดล local เท่านั้น (`allowed_models` ใน `config.json`)
ถ้าคุณคือ Claude, Codex หรือ Gemini ให้หยุด และใช้สกิล `plan-for-local`

`TOOL` = `scripts/local_llm.py` ในโฟลเดอร์ของสกิลนี้ ใช้ path เต็ม
`PLAN` = โฟลเดอร์ที่มี `STATE.md`

## ทำซ้ำจนจบ

1. รัน `python -X utf8 TOOL next PLAN`
2. ทำตาม task ที่แสดง ทีละข้อ ตามลำดับ
3. คัดลอกคำสั่ง `done` ที่ท้ายผลของ `next` ไปรัน
4. ได้ `PASS`: กลับไปข้อ 1
5. ได้ `FAIL`: ทำตาม "What to do now" แล้วรัน `done` เดิม เพิ่ม `--note "สาเหตุและวิธีแก้"`
6. ได้ `BLOCKED`, `ERROR` หรือ `ALL TASKS DONE`: หยุดและรายงานข้อความนั้น

## ห้าม

- ห้ามแก้ `STATE.md`, `CONTEXT.md`, `steps/` สคริปต์เป็นผู้ติ๊กสถานะ
- ห้ามอ่านทั้งแผน `next` ให้ข้อมูลครบแล้ว
- ห้ามเดา ถ้า task ไม่ได้บอก ให้หยุดและรายงาน
- ห้ามแก้ไฟล์ที่ไม่อยู่ในบรรทัด "แก้ไขได้"
- ห้ามบอกเวลาเอง สคริปต์จับเวลาให้
- ห้ามรันคำสั่งอื่นของ TOOL นอกจาก `next` และ `done`

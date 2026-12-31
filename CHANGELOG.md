# Changelog

## 0.2.0

- เปลี่ยนชื่อสกิล: `plan-for-local` → `llm-manager`, `run-local-plan` → `llm-worker` ตัวติดตั้งย้ายค่าเดิมให้
- เพิ่ม `/llm-manager` และ `/llm-worker` ทำงานเฉพาะเมื่อผู้ใช้เรียก
- เพิ่ม `/llm-help` อธิบายเครื่องมือและวิธีใช้
- `llm-manager` จบที่แผนล็อกแล้ว `llm-worker` เป็นตัวสั่งลงมือ
- โหมดเร็วเป็นค่าเริ่มต้น: `stress --final --quick` สอบรอบเดียว

## 0.1.0

- แยกสกิลวางแผน (`plan-for-local`) กับลงมือ (`run-local-plan`)
- `local_llm.py`: สอบ, stress test, ลด context, ล็อกแผน, ลงมือ, ตรวจผล
- Learning ledger: เช็กอินและเช็กเอาต์จากสัญญาณของ OpenCode แยก `work`, `wait`, `total`
- `bench` แข่งวิธีเขียน task โดยใช้คุณภาพเป็นด่านแรก
- Playbook และทางสำรอง ซ่อมแผนเองได้ 2 รอบต่อ task
- งานสร้างสรรค์แบบล็อกทิศทางไว้ก่อน
- เพดานเวลาต่อ task และหยุด session บนเซิร์ฟเวอร์จริงเมื่อหมดเวลาหรือปิดโปรแกรม
- `doctor` และตัวล็อก agent: agent หายหรือถูกแก้แล้วไม่เรียกโมเดล
- `install.py`: เลือกโมเดล ติดตั้ง อัปเดต ดูสถานะ ถอน คืนของเดิมเมื่อพลาด
- `AGENT_INSTALL.md`: คู่มือให้ agent ใน OpenCode ติดตั้งเอง

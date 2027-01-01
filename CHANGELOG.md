# Changelog

## 0.4.0

- **ข้อสอบไม่ตกเพราะรูปแบบใบตอบ (เฉลยและเกณฑ์ `pass_percent` เท่าเดิม):**
  - อ่านใบตอบที่โมเดลใส่ `{` หรือ `}` เกินระหว่างข้อได้ ความเสียหายแบบอื่น ข้อที่ไม่ได้ถาม หรือข้อซ้ำ ยังนับว่าตกทั้งใบ
  - ถามใหม่ใน session ใหม่ 1 ครั้งเมื่อใบตอบไม่มีทั้ง start code และ end code เพราะพิสูจน์ไม่ได้ว่าโมเดลเห็นไฟล์แนบ ถ้าขาดแค่ตัวเดียว (context ถูกตัด) หรือตอบผิด จะไม่ถามใหม่ และพิมพ์จำนวนครั้งที่ถามใหม่ในผลสอบเสมอ
- **คำสั่ง `Check:` บน Windows เป็นข้อความเปิดเผย:** เขียนคำสั่งลง `%TEMP%\local_llm_checks\*.ps1` แล้วรันผ่าน `run_check.ps1` แทนการส่งเป็น base64 เพื่อให้คนและโปรแกรมป้องกันไวรัสอ่านได้ว่าจะรันอะไร
- **วัดชื่อโมเดล Manager และเวลาเตรียมของทั้งหมดใน Learning Ledger (`v: 3`):**
  - ดึงชื่อโมเดล Manager (`provider/model#variant`) และจำนวน token จริงจาก `opencode session export --sanitize` อัตโนมัติตอน `seal` (พร้อม `--manager-model` สำหรับรันนอก OpenCode) และแปะ `manager_model` ลงทุกแถวงานของ Worker
  - จับเวลาเตรียมแผนอัตโนมัติตั้งแต่ `learn` (หรือ `prep start`) จนถึง `seal` แยกเป็น `work_sec` (หักช่วงเวลาที่รอผู้ใช้พิมพ์ตอบข้าม turn), `probe_sec` (เวลาสำรวจระบบผ่าน `probe`), และ `verify_sec` (เวลาสอบ `exam`/`stress`/`diet`/`bench`) รวมถึงแยก stage `initial` กับ `repair` ตอนซ่อมหลัง `BLOCKED` โดยไม่ปนกับสถิติ `task_runs()` ของโมเดลเล็ก
  - เพิ่มสรุปประสิทธิภาพการเตรียมแผนของ Manager และอัตราผ่านรอบแรกแยกตามคู่ `Manager -> Worker` ใน `report` และ `learn`
- **คลังความรู้จากการ Probe และ Shared Snippet Bank (`kb.py` + คำสั่ง `probe`):**
  - เพิ่มคำสั่ง `probe search`, `probe list`, `probe record`, และ `probe export` เก็บการ์ดความรู้แบบ upsert ตาม `(topic, key, os)` ลง `~/.local/share/local_llm/probes.jsonl`, `kb.md`, และ `snippets/<topic>/<key>.<ext>`
  - บังคับผูกคำสั่งยืนยันจริง (`--cmd`) ก่อนเข้าคลังกลาง, ตรวจ syntax ของ Python snippet อัตโนมัติ, แทนที่ path โปรเจกต์/ผู้ใช้ด้วย `<PROJECT>`/`<HOME>`, และบล็อกข้อความที่มี secret/token
  - อัปเดต `install.py --uninstall --purge` ให้ล้าง `probes.jsonl`, `kb.md`, `active_prep/`, และ `snippets/` อย่างปลอดภัยโดยไม่แตะไฟล์ส่วนตัวอื่น
- **ระบบ ETA สดของทั้งงาน (`eta.json` + `eta.log`):**
  - คำนวณเวลาที่ทั้งงานคาดว่าจะเสร็จ (`eta`, `eta_clock` เป็นเวลาจริงบนนาฬิกา) โดยเทียบ `pace` จากผลรันจริงในแผนนี้ก่อน แล้วค่อย fallback ไปประวัติใน ledger / ค่า estimate ของ task
  - แสดง ETA ทั้งงานและอัปเดตสดทุก `PROGRESS_EVERY` (15s) ระหว่าง `work` (ต่อท้าย `+` เมื่อเกินเวลาที่คาดไว้), สรุปใหม่ทุกครั้งที่เริ่ม task / ผ่าน / retry / rewind / blocked / เสร็จสิ้น, บันทึกล่าสุดลง `<plan>/.local_llm/eta.json` และต่อท้ายประวัติลง `<plan>/.local_llm/eta.log`, และแสดง ETA ใน `status`

## 0.3.0

- **อุดช่องโหว่เชิงระบบจากงานรันจริง 12 จุด (Runtime + Plan Validator + Skills/Agents):**
  - **Fail-fast multi-line `Check:` / `Preflight:`:** รันทีละคำสั่งทั้งบน Windows PowerShell (AST statement runner) และ POSIX `sh -e` บรรทัดแรกพังตกทันที ไม่โดนบรรทัดท้าย `echo OK` กลบ
  - **ดักไฟล์เก่าค้างดิสก์ (`stale_output` + SHA-1 snapshot):** `guard.snapshot()` เก็บ SHA-1 ของไฟล์ `<= 1 MB` และ `settle()` ปฏิเสธผลตรวจถ้าไฟล์ผลงานใน `May change:` ไม่ได้ถูกเขียนหรืออัปเดตจริงในรอบนั้น
  - **กักไฟล์แปลกปลอมอัตโนมัติ (`quarantine_files`):** ย้ายไฟล์ใหม่นอก `May change:` เข้า `.local_llm/quarantine/<task>-<run>-a<attempt>/` ก่อนรัน `Check:` (และตอน rollback ของ `refine_once`) โดยไม่ต้องเปิดสิทธิ์ลบไฟล์ให้ `local-worker`
  - **ซ่อมกลไก `on_fail_rewind` และ Separation of Duties:** รีเซ็ตทุก task ในช่วง `rewind_to..task` กลับเป็น `[ ]`, สำหรับ `Kind: check` จะ rewind ทันทีเมื่อ QC ไม่ผ่านโดยไม่เผารอบ retry เปล่า, `CHECKPOINT` หยุดเฉพาะตอนเดินหน้าข้าม phase, และ `check_plan.py` บล็อกไม่ให้ task `check` ที่ตั้ง `on_fail_rewind` มีสิทธิ์แก้ไฟล์ผลงานของ task ก่อนหน้า
  - **เพิ่มด่านตรวจ `check_plan.py`:** ตรวจลำดับหัวข้อใน `steps/P*.md`, ตรวจ syntax ของ helper ใน `tools/`/`checks/` และดัก `TODO`/`NotImplementedError` ในงาน `Style: script`, เตือนคำสั่งตรวจตื้น (`Test-Path`/ขนาดไฟล์อย่างเดียว), เตือนไฟล์สื่อ (MP4/MOV/WAV ฯลฯ) ที่ไม่ probe container/duration, และเตือนไฟล์ระดับ root
  - **ยกระดับกฎ `llm-manager`, `llm-worker` และ `local-worker`:** บังคับ `tools/plan_constants.py` ร่วมกันทั้งแผน, สคริปต์สร้างซีนแบบ idempotent, แยกข้อความแสดงผลออกจากคำสั่งฟอนต์/prompt, ตรวจภาษาแปลกปลอม (Hangul/CJK token leak), ตรวจความยาวคลิปเทียบช่วงเวลาบนไทม์ไลน์จริง, และป้องกันการหมุนกล้องหลอก `mean_frame_diff`
- **รวมชุดอัปเกรด `qwen4-cyber`:** เพดาน context ใหม่ (`4000`/`8000`/`16000`), ข้อสอบ `cause_effect` + `why` + `diagnosis:`, สถานะ `[?]` `BREAKDOWN`, `session: fresh` / `session: continue <key>`, live emoji `work` logs, และ Risk-Based Polish + `Double Check`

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

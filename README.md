# 🤖 local-llm-plan-kit

**Flagship model วาง plan → local LLM execute → script verify ทุก task**

Skills + CLI toolkit สำหรับ [OpenCode 2](https://opencode.ai) ให้ Claude, GPT หรือ Gemini ทำ task breakdown แล้ว handoff ให้ local LLM ของคุณรันทีละ task แบบ context น้อยที่สุด

> *English: A flagship model plans, your local LLM executes, and a script verifies every task. OpenCode 2 only. To install, open this folder in OpenCode and say: "Install this repo by following AGENT_INSTALL.md".*

> ⚠️ **Experimental 0.4.0** ทดสอบบน Windows กับงานจริงและ sample project แล้ว local LLM รัน shell command บนเครื่องได้จริง ควร backup หรือ commit งานก่อนใช้

## 💡 Why

| Pain point ของ local LLM | วิธีที่ kit นี้ใช้ |
|---|---|
| หลุดโฟกัสเมื่อ context ใหญ่ | 🔁 ค่าเริ่มต้น `session: fresh` และต่อ session เดิมได้ด้วย `session: continue <key>` (auto-reset เมื่อ fail/timeout หรือ context เกินงบ) |
| เคลมว่า done ทั้งที่ยังไม่เสร็จ | ✅ script รัน check command และอัปเดต state เอง |
| Hallucinate เมื่อข้อมูลไม่พอ | 🧠 ต้องผ่าน exam ก่อน รวมข้อ `NOT_IN_PLAN`, `cause_effect` และให้ตอบเหตุผลสั้นๆ (`why`) |
| ติด error loop / เหตุผลบิดเบือน | 🧩 มี playbook, fallback, retry limit และสถานะ `[?]` `BREAKDOWN` เพื่อแตกงานย่อย |
| Overthinking | ⏱️ มี timeout ต่อ task, live polling ดูสถานะสด และ interrupt session ถึงฝั่ง server |

> 📺 **Live status ของน้อง (`work`):** `🚀` เริ่ม task · `📅`/`⏱️` ETA เสร็จกี่โมง (อัปเดตทุก 15 วิและทุกครั้งที่ task จบ/retry/rewind พร้อม log ลง `.local_llm/eta.json` และ `eta.log`) · `⏳` รอตอบ · `⌛` ยังค้างอยู่ที่ step เดิม · `💬` กำลังตอบ · `🔧` กำลังเรียก tool · `📊` สรุป token/เวลา · `✅` ผ่าน · `❌` ไม่ผ่าน

## ⚖️ Subagent ทั่วไป vs local-llm-plan-kit

| ประเด็น | 🔀 Subagent ทั่วไป | 🤖 local-llm-plan-kit |
|---|---|---|
| **การวางแผนและตรวจความเข้าใจ** | สั่งแล้วลงมือเลย ไม่มีด่านทดสอบว่าเข้าใจโจทย์จริง | Flagship แตก task + สอบ `exam` (`cause_effect` + `why`) + `seal` ด้วย hash ก่อนเริ่ม |
| **เกณฑ์คำว่า "เสร็จ"** | เชื่อคำรายงานของโมเดลเอง | Script รัน check command และอัปเดต `STATE.md` เอง |
| **การคุมบริบท (Context)** | Context โตไปเรื่อยๆ เสี่ยงหลุดโฟกัส | ส่งเฉพาะ task packet เลือกได้ทั้ง `session: fresh` และ `session: continue <key>` พร้อม auto-reset เมื่อเกินงบ |
| **ความปลอดภัย** | อาศัยคำสั่งใน prompt เป็นหลัก | จำกัดสิทธิ์ใน agent file, ห้าม `sleep`/`Start-Sleep`, กักไฟล์นอก `May change` เข้า `.local_llm/quarantine/`, ดัก `stale_output` และตรวจ `forbidden_change` |
| **เมื่อพลาดหรือเหตุผลบิดเบือน** | มักวนแก้ลูปเดิมหรือให้คนเข้ามาแก้ขัด | Playbook → Fallback → `on_fail_rewind` (ย้อนซ่อมต้นเหตุทั้งช่วง) → `[?]` `BREAKDOWN` → `BLOCKED` |
| **ความโปร่งใสระหว่างรัน** | เห็นแค่ตอนจบหรือข้อความยาวเหยียด | Live polling แสดงชื่อโมเดล, step ปัจจุบัน, ลดบรรทัดซ้ำ และเส้นคั่นอ่านง่าย |
| **ต้นทุนและความเร็ว** | ใช้โมเดลใหญ่ทำงานซ้ำๆ เปลือง token/cost | Flagship วางแผนครั้งเดียว แล้วให้ local LLM รันงานจริงด้วย cost ต่ำ |

> *Subagent เหมาะกับงานสั้นๆ ที่โมเดลใหญ่ทำเองได้ทันที ส่วน `local-llm-plan-kit` สร้างมาเพื่อให้โมเดลเล็กทำงานหลายขั้นตอนได้แม่นยำ ตรวจสอบได้จริง และไม่หลุดลูปจนคนต้องเข้ามาแก้ขัดบ่อยๆ*

## 🚀 Quick start

### 1. Install

**Requirements:** OpenCode 2, Python 3.10+ และ local model ที่ connect กับ OpenCode แล้ว

แนะนำให้ agent ติดตั้งให้ เปิด repo นี้ใน OpenCode ที่ Build mode แล้ว prompt:

> ติดตั้งจาก repo นี้ ตาม AGENT_INSTALL.md

agent จะถามว่าใช้ local model ตัวไหน kit นี้ model-agnostic ไม่ lock กับ model ใด

<details>
<summary>Manual install</summary>

```text
python install.py --list-models
python install.py --model provider/model
```

จากนั้นรัน `doctor` command ที่ installer แสดง ทุก check ต้องขึ้น `PASS`

</details>

### 2. Prompt

> 💡 **ลำดับที่แนะนำสำหรับงานใหญ่/ซับซ้อน:**
> 1. **Probe ก่อน:** สำรวจเครื่องมือ, path, เวอร์ชัน, ข้อมูลนำเข้า และข้อจำกัดจริงให้ครบ
> 2. **วางกรอบใน Plan mode:** ตกลงเป้าหมาย, ผลลัพธ์ที่ถือว่าเสร็จ และวิธีแบ่ง phase ให้ชัด
> 3. **สลับเป็น Build mode แล้วเรียก `/llm-manager`:** ให้สร้างแผน, เตรียม `tools/`, สอบ `exam` และ `seal` จากนั้นค่อยเรียก `/llm-worker`

> 🪟 **วิธีใช้งานที่แนะนำ (เปิด OpenCode 2 หน้าต่าง):**
> 1. **สร้างโฟลเดอร์งาน** แล้วเปิด OpenCode ในโฟลเดอร์นั้น **2 หน้าต่าง**
> 2. **หน้าต่างที่ 1 (Manager):** เลือกโมเดลใดก็ได้ *(แนะนำ flagship เช่น Claude, GPT หรือ Gemini 4)* แล้วสั่ง `/llm-manager` เพื่อวางแผนตารางงานทั้งหมด, เตรียม `tools/`, สอบ `exam` และ `seal` ให้เสร็จ
> 3. **หน้าต่างที่ 2 (Worker):** พอแผนล็อกเรียบร้อยแล้ว ให้สั่ง `/llm-worker` เพื่อรันงานตามแผนจนจบ (แยกหน้าต่างกันทำให้ดู log สดได้สะดวกและไม่ปน context กัน)

เปิด project ของคุณใน Build mode เลือก flagship model แล้วเรียกตามลำดับ:

```text
/llm-manager merge ไฟล์ CSV ใน data/ เป็น report เดียว ห้ามแก้ source file
/llm-worker
```

| Command | ใครทำ | หน้าที่ |
|---|---|---|
| `/llm-manager <งาน>` | flagship | แตก task → exam → seal แล้วหยุด |
| `/llm-worker [plan folder]` | local LLM | execute plan ที่ seal แล้ว script verify ทุก task |
| `/llm-help [คำถาม]` | model ที่เลือกอยู่ | อธิบายว่า kit นี้คืออะไรและใช้ยังไง |

- **Manual only:** ถ้าไม่เรียก command session จะทำงานตามปกติ skill ไม่ auto-invoke
- **รวดเดียวจบ:** `/llm-manager แล้วรันเลย: <งาน>`
- **งานสำคัญ:** `/llm-manager เต็ม: <งาน>` ใช้ stress test ครบทุก round ส่วน default เป็น quick mode ที่ exam รอบเดียว

ใส่ 3 อย่างนี้ใน prompt จะแทบไม่ถูกถามกลับ:

1. **Goal:** งานที่ต้องทำ
2. **Definition of done:** ผลแบบไหนถือว่าเสร็จ
3. **Constraints:** สิ่งที่ห้ามแตะ

## 🔄 Workflow

```text
/llm-manager
   ↓
PLAN      flagship สำรวจ environment → แตก task → ออก exam
   ↓
EXAM      local LLM ทำ stress test ── fail → flagship แก้ plan
   ↓ pass
SEAL      lock plan ด้วย hash แก้ทีหลังต้อง re-test
   ↓
/llm-worker
   ↓
EXECUTE   local LLM ทำทีละ task ⇄ script verify
   ↓
REPORT    output, timing และ lessons learned
```

### 🛠️ Self-healing

เมื่อ check ไม่ผ่าน ระบบ escalate ตามลำดับ:

1. **Playbook:** inject เฉพาะ fix ที่ match กับ error ถ้าไม่มี ให้ local LLM debug เอง
2. **Fallback:** เปลี่ยนไปใช้ approach สำรอง (ถ้า plan เตรียมไว้)
3. **Blocked:** ครบ 3 attempts แล้วหยุด ให้ flagship repair plan ไม่เกิน 2 ครั้งต่อ task

Human-in-the-loop เฉพาะเมื่อ local LLM แก้ protected file, connect model ไม่ได้ หรือ repair ครบแล้วยัง fail

## ✨ Features

### 📝 Pre-flight exam

Question 8 types: `recall`, `paraphrase`, `fallback`, `forbidden`, `missing`, `near_miss`, `order`, `cause_effect`

Grading เป็น deterministic เทียบกับ answer key ตรงๆ ไม่ใช้ LLM-as-a-judge และมี reserve question bank กัน plan ที่ overfit กับข้อสอบ

### 🥗 Context diet

`diet` ตัด line ที่ไม่จำเป็นออกจาก task packet แล้ว re-run exam ถ้า score ตกจะใส่คืน

### 🎨 Creative mode

Flagship กำหนด art direction, constraints และ decision rules ไว้ก่อน จากนั้น local LLM brainstorm ไอเดีย script เลือกด้วย scoring แล้วค่อย execute ส่วนเรื่อง taste รอคุณ review ตอนจบ โดยไม่ block task อื่น

### 📈 Learning ledger & Reusable Probe KB

Script log ทั้งฝั่ง Manager และ Worker ไว้ 2 ชั้นเพื่อให้ `llm-manager` วางแผนฉลาดขึ้นและไม่ต้อง probe ซ้ำข้ามโปรเจกต์ โดยไม่รั่วข้อมูลลับ:
- **ส่วนตัวในแผน (`<plan>/.local_llm/`):** เก็บครบทั้ง `ledger.jsonl` (รวม error text และคำอธิบายของโมเดลสำหรับเติม `playbook.json`) และผลรัน `probes.jsonl`
- **แชร์ข้ามทุกแผน (`~/.local/share/local_llm/`):**
  - `ledger.jsonl` / `lessons.md`: เก็บเฉพาะตัวเลข หมวดหมู่ ชื่อโมเดล **Manager (`manager_model`)** และเวลาเตรียมของทั้งหมด (`work_sec` หักเวลารอผู้ใช้ตอบข้าม turn, แยกย่อย `probe_sec` และ `verify_sec` จากการสอบ `exam`/`stress`/`diet`/`bench`) เทียบกับอัตราผ่านรอบแรกของ Worker
  - `probes.jsonl` / `kb.md` / `snippets/<topic>/<key>.<ext>`: คลังความรู้จากการ probe และ **Shared Snippet Bank** ที่ผ่านการรันยืนยันจริง (`exit 0`), ตรวจ syntax อัตโนมัติ, แทนที่ path โปรเจกต์ด้วย `<PROJECT>`, และบล็อก secret/token ก่อนบันทึก ดึงกลับมาใช้ซ้ำได้ทันทีด้วย `probe search` และ `probe export`

`learn` สรุปสถิติเพื่อช่วยเลือก `style` (`script`/`skeleton`/`steps`), ตั้ง `เวลาคาด`, วัดเวลาเตรียมของและคุณภาพการส่งงาน (`Manager -> Worker`), จับ **error ที่เกิดซ้ำบ่อย**, และแสดงหัวข้อในคลังความรู้จากการ probe ที่มีอยู่

| Metric | ความหมาย |
|---|---|
| `work` | เวลาทำงานจริง (ของ Worker: check-in ถึง check-out · ของ Manager: เวลาเตรียมแผนหักช่วงรอมนุษย์ตอบ) |
| `wait` | startup, network latency, queue หรือช่วงรอผู้ใช้ตอบคำถาม |
| `total` | wall-clock time ที่รอจริง |

### 🏁 Benchmark

`bench` ทำ A/B test ของ task เดียวกันหลาย variant ใช้ quality เป็น gate แรก fail ครั้งเดียวคือตกรอบ แล้วจึงเทียบ `work` time กับ output tokens

## 📊 Early benchmark

Setup: qwen4 บน Ollama, reasoning effort `low`, งาน CSV transform

| Variant | สิ่งที่เตรียมให้ | Work time | Runs |
|---|---|---|---|
| `script` | script พร้อมรัน | **4–12s** | 3 |
| `skeleton` | code skeleton + TODO | 17–44s | 3 |
| `steps` | instruction เป็นข้อ | 28–41s | 2 |

Pass ทุก run แต่ sample size ยังเล็ก ตัวเลขจริงขึ้นกับ model และ hardware ของคุณ

**Takeaway:** ยิ่ง local LLM ต้อง generate token น้อย งานยิ่งจบเร็ว

## 🧰 CLI reference

ปกติ flagship เรียกให้เอง ถ้าจะรันเอง tool อยู่ที่
`~/.config/opencode/skills/llm-worker/scripts/local_llm.py`

```text
python -X utf8 local_llm.py doctor
```

| Command | หน้าที่ |
|---|---|
| `doctor` | health check ของ installation และ model connection |
| `status <plan>` | ดู progress และ ETA เสร็จกี่โมง |
| `work <plan> --all` | execute ต่อจนจบ plan |
| `report <plan>` | ดู timing และจำนวน attempts |
| `review <plan> P1.2 accept` | approve งาน creative |
| `review <plan> P1.2 redo --note "..."` | ส่ง feedback ให้ทำใหม่ |
| `learn` | สรุป lessons จากทุก plan |

ดู command ทั้งหมดด้วย `--help`

## ⚙️ Configuration

แก้ที่ `~/.config/opencode/skills/llm-worker/config.json` custom value ไม่หายเมื่อ update

| Key | Default | ความหมาย |
|---|---|---|
| `max_attempts` | 3 | attempts ต่อ task |
| `max_repairs` | 2 | จำนวนครั้งที่ repair plan ได้ต่อ task |
| `max_rewinds` | 1 | จำนวนครั้งสูงสุดที่ task `check` ย้อนกลับ (`on_fail_rewind`) ไปซ่อมต้นเหตุอัตโนมัติ |
| `time_limit.factor` | 4 | timeout = estimate × ค่านี้ |
| `time_limit.min_sec` | 120 | timeout ขั้นต่ำ (วินาที) |
| `exam.stress_repeat` | 3 | จำนวน rounds ของ stress test |
| `ideas` | 3 | จำนวน ideas ต่องาน creative |

เปลี่ยน model ด้วย `python install.py --model provider/model` อย่าแก้ใน config ตรงๆ เพราะ agent files ต้อง sync ตาม

<details>
<summary>ลด reasoning effort เมื่อ model overthink</summary>

เพิ่ม variant ใน `opencode.jsonc`

```jsonc
"providers": { "provider": { "models": { "model": {
  "variants": [{ "id": "low", "settings": { "reasoningEffort": "low" } }]
} } } }
```

แล้วรัน `python install.py --model "provider/model#low"` บาง model อาจไม่ support

</details>

## 🔒 Security & privacy

- **Sandbox ไม่สมบูรณ์:** file tools เขียนนอก project ไม่ได้ แต่ script ที่ local LLM เขียนเองยังทำได้
- **Protected files:** detect หลังไฟล์ถูกแก้แล้ว ระบบ stop ให้ แต่ไม่ rollback
- **Fail-safe permissions:** ถ้า agent file หายหรือถูกแก้ tool จะไม่เรียก model
- **Data flow:** เนื้อหางานถูกส่งไปยัง provider ของ flagship และ model ที่คุณเลือกเป็นตัว execute
- **Local ledger:** สถิติรวมอยู่ที่ `~/.local/share/local_llm` เก็บ metrics, task type และชื่อ model ส่วน error log อยู่ใน plan folder
- **OpenCode config:** installer ไม่อ่านและไม่แก้ `opencode.json(c)`

## 🔄 Update & uninstall

```text
python install.py                      update
python install.py --status             ดู version และไฟล์ที่ถูก modify
python install.py --uninstall          uninstall แต่เก็บ ledger และ backups
python install.py --uninstall --purge  uninstall พร้อมลบ ledger และ backups
```

ไฟล์ที่ถูก overwrite จะ backup ไว้ที่ `~/.config/opencode/backups/` ถ้า install fail กลางทางจะ rollback ให้ และไม่แตะ plan ใน project ของคุณ

**Update จาก 0.1.0:** skill เปลี่ยนชื่อจาก `plan-for-local` และ `run-local-plan` installer ย้าย config ให้และลบโฟลเดอร์เก่าหลัง backup

## 🩺 Troubleshooting

| Symptom | Fix |
|---|---|
| `FAIL agents` | รัน `python install.py` อีกครั้ง |
| `FAIL model` | เช็กชื่อด้วย `python install.py --list-models` แล้วเลือกใหม่ |
| `FAIL answer` | เช็กว่า model server online อยู่ |
| `plan is not sealed` / `plan changed` | ให้ flagship re-test และ seal ใหม่ |
| `BLOCKED` | อ่าน `BLOCKED.md` ใน plan folder |
| `a plan is running now` | รอ plan จบก่อน install หรือ uninstall |
| `wait` สูง | bottleneck อยู่ที่ network หรือ server ไม่ใช่ plan |

## 📁 Project structure

```text
AGENT_INSTALL.md         install guide สำหรับ agent
install.py               install / update / uninstall
config.example.json      default config
agents/                  permission ของ local LLM แต่ละ role
commands/                /llm-manager, /llm-worker และ /llm-help
skills/llm-manager/      planner skill + templates
skills/llm-worker/       executor skill + CLI
skills/llm-help/         help skill
examples/lab/            sample plan 4 tasks + bench variants
tests/                   installer tests
```

## ⚠️ Known limitations

- Exam 100% แปลว่าเข้าใจ plan ไม่ได้ guarantee ว่างานจะสำเร็จ
- Quality ของ output เชื่อได้เท่ากับ check command ใน plan
- End-to-end ทดสอบผ่านกับ sample งาน merge CSV 1 task เท่านั้น ยังไม่ได้ทดสอบ auto-repair
- ยังไม่ได้ทดสอบบน macOS และ Linux

## 🧪 Development

```text
python -X utf8 -m unittest discover tests
cd skills/llm-worker/scripts
python -X utf8 -m unittest test_local_llm
```

Unit tests ไม่เรียก model จริง ห้าม commit `opencode.jsonc` หรือ `config.json` ของคุณ เพราะอาจมี API key

## 📄 License

[MIT](LICENSE)

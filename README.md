# 🤖 local-llm-plan-kit

### ให้โมเดลใหญ่สอนงานครั้งเดียว แล้วให้โมเดลเล็กในเครื่องทำซ้ำเองได้ทุกสัปดาห์

โมเดลใหญ่ (Claude, GPT, Gemini) เรียนรู้วิธีทำงานของคุณ สร้างเครื่องมือกับแผนให้ แล้วโมเดลเล็กในเครื่องรับไปทำต่อ โดยมี **script ตรวจทุกขั้น** ไม่ใช่เชื่อคำว่า "เสร็จแล้ว" ของโมเดล

ใช้กับ [OpenCode 2](https://opencode.ai) · ไม่ผูกกับโมเดลใด · [MIT](LICENSE)

> *English: A flagship model learns your workflow once and hands your local LLM a tested plan and tools. A script verifies every task. OpenCode 2 only. To install, open this folder in OpenCode and say: "Install this repo by following AGENT_INSTALL.md".*

**[ผลทดสอบ](#-ผลทดสอบจริง)** · **[เหมาะกับใคร](#-ควรใช้เมื่อไร)** · **[เริ่มใช้](#-เริ่มใช้)** · **[สอน workflow](#-สอน-workflow-ของคุณ)** · **[ระดับการช่วยเหลือ](#%EF%B8%8F-ระดับการช่วยเหลือ)** · **[คู่มือสำหรับคน](#-ใครเป็นใคร)**

## 📊 ผลทดสอบจริง

งานเดียวกัน 5 รอบ ข้อมูลไม่ซ้ำกัน: รวมรายงานจากหลายไฟล์เป็นยอดต่อคน ทั้งชื่อพิมพ์ไม่เหมือนกัน ไฟล์ไทยคนละ encoding และหน่วยปนกัน ตัวตรวจลับเทียบเฉลยที่สร้างไว้ก่อน

| | รอบ 1 | รอบ 2 | รอบ 3–5 |
|---|---|---|---|
| **A** | โมเดลใหญ่ทำ | โมเดลใหญ่ทำ | โมเดลใหญ่ทำ |
| **B** | โมเดลใหญ่เรียนรู้และทำ | โมเดลใหญ่วางแผนและช่วย โมเดลเล็กทำ | **โมเดลเล็กทำเอง ไม่เรียกโมเดลใหญ่** |

<!-- benchmark:start (made by examples/benchmark/report.py) -->

![กราฟผล benchmark](examples/benchmark/chart.svg)

| รวม 5 รอบ | A: โมเดลใหญ่ทำเอง | B: พี่สอนน้อง |
|---|---:|---:|
| **ผลถูกต้องทั้งไฟล์** | 15/15 | 15/15 |
| **Token โมเดลใหญ่ รวม** | 444K (441K–559K) | 1.75M (1.65M–2.85M) |
| ├ input (ใหม่ + เขียน cache) | 53K (48K–56K) | 208K (184K–216K) |
| ├ input (อ่าน cache) | 378K (371K–483K) | 1.52M (1.40M–2.57M) |
| └ output | 18K (18K–21K) | 51K (47K–59K) |
| **Token โมเดลใหญ่ เฉพาะรอบ 3–5** | 264K (245K–402K) | 0 |
| **ค่าใช้จ่ายโมเดลใหญ่** ¹ | 192K (187K–223K) | 653K (619K–822K) |
| **Token โมเดลเล็ก รวม** (ในเครื่อง) | 0 | 364K (339K–551K) |
| ├ input (รวม cache) | 0 | 352K (331K–533K) |
| └ output | 0 | 13K (8K–19K) |
| **เวลารวม** | 3:06 (2:52–3:23) | 14:44 (11:19–16:04) |
| **เวลาเฉพาะรอบ 3–5** | 1:46 (1:41–2:12) | 1:02 (1:01–1:45) |

<sub>ค่ากลางจาก 3 ชุด (ต่ำสุด–สูงสุด) · opus#high กับ qwen4-code:latest#low · 2027-01-02 · kit 0.7.0 · ¹ คิดเป็น input token ใหม่ ตามอัตราส่วนราคา: เขียน cache ×1.25, อ่าน cache ×0.1, output ×5</sub>

- **Token โมเดลใหญ่ใน 5 รอบ:** B ใช้ 3.8 (3.1–6.4) เท่าของ A · คุ้มทุนราวรอบที่ **19 (16–33)**
- **ค่าใช้จ่าย โมเดลใหญ่ใน 5 รอบ:** B ใช้ 3.4 (2.8–4.4) เท่าของ A · คุ้มทุนราวรอบที่ **17 (14–23)**
- **ความเร็วรอบ 3–5:** โมเดลเล็กที่มีแผนเร็วเป็น 1.6 (1.0–2.1) เท่าของโมเดลใหญ่ทำเอง

**ตั้งแต่ 0.8.0: รอบ 2 ใช้ทางลัด `lab handover`**

| เฉพาะรอบ 2 (วางแผน สอบ และทำ) | แผนเต็ม (0.7.0) | ทางลัด (0.8.0) |
|---|---:|---:|
| **ผลถูกต้องทั้งไฟล์** | 3/3 | 3/3 |
| **Token โมเดลใหญ่** | 1.21M (1.07M–2.30M) | 265K (253K–611K) |
| **ค่าใช้จ่ายโมเดลใหญ่** ¹ | 435K (369K–585K) | 115K (106K–179K) |
| **Token โมเดลเล็ก** | 265K (234K–351K) | 15K |
| **เวลา** | 9:54 (6:17–12:02) | 1:43 (1:32–2:26) |

<sub>ค่ากลางจาก 3 ชุด ใช้ lab เครื่องมือ และข้อมูลเดิมของ B ทำใหม่เฉพาะรอบ 2 และรอบ 3 (รอบ 3 ถูก 3/3 โดยไม่ใช้โมเดลใหญ่) · ถ้ารวมกับรอบ 1 เดิม จุดคุ้มทุนตาม token <b>คาดว่า</b>เร็วขึ้นเป็นรอบที่ 9 (9–13) เป็นการคำนวณ ยังไม่ได้วัดครบ 5 รอบ</sub>

**โมเดลเล็กตัวเดิม ข้อมูลเดียวกัน ต่างกันที่มีแผนกับเครื่องมือหรือไม่**

| ชุด/รอบ | โมเดลเล็กลำพัง | โมเดลเล็ก + แผน + เครื่องมือ | ต่างกัน | Token โมเดลเล็ก |
|---|---|---|---:|---:|
| 1/3 | 30:19 หมดเวลา ❌ | 0:17 ✅ | ≥ 108 เท่า | 19.1M → 31K |
| 1/4 | 2:16 ✅ | 0:18 ✅ | 7.6 เท่า | 108K → 31K |

<sub>โมเดลเล็กลำพังวัดได้ 4 รอบจาก 1 ชุด ถูก 3/4 จึงเป็นสัญญาณเบื้องต้น ไม่ใช่ค่าเฉลี่ย · หมดเวลาที่ 30 นาที</sub>

<!-- benchmark:end -->

**สรุปตรงๆ:** ค่าสอนแพงกว่าการให้โมเดลใหญ่ทำเองไม่กี่รอบ สิ่งที่ได้คืนคือรอบต่อๆ ไปที่ไม่ใช้โมเดลใหญ่เลย และผลยังถูกเท่ากัน เดิมค่าใช้จ่ายส่วนใหญ่อยู่ที่รอบ 2 คือเขียนแผน สอบ และซ้อม ทางลัดใน 0.8.0 จึงแก้ตรงนั้น แต่ถ้าทำแค่ไม่กี่รอบ ให้โมเดลใหญ่ทำเองยังถูกกว่า กราฟและตารางแรกเป็นผลของ 0.7.0

[ผลแยกรอบ รอบที่ไม่นับ และข้อจำกัด](examples/benchmark/RESULTS.md) · [ผลดิบ](examples/benchmark/results/results.jsonl) · รันเอง: `python examples/benchmark/run.py <โฟลเดอร์ว่าง>` (ใช้โควตาโมเดลใหญ่หลายล้าน token)

## 🎯 ควรใช้เมื่อไร

| ✅ เหมาะ | ❌ ให้โมเดลใหญ่ทำเองดีกว่า |
|---|---|
| งานเดิมที่มีข้อมูลใหม่มาเรื่อยๆ หลายสิบรอบ | งานครั้งเดียวหรือไม่กี่รอบ |
| อยากให้งานประจำรันในเครื่อง ไม่กินโควตา | ต้องการผลเร็วที่สุดในวันนี้ |
| ตรวจผลด้วย script ได้ว่าถูกหรือผิด | ผลเป็นเรื่องรสนิยมล้วนๆ |
| โมเดลเล็กทำเองแล้วหลุดหรือวนลูป | ไม่มีโมเดลในเครื่องที่ใช้ tool ได้ |

ขั้นวางแผนส่งเนื้อหางานให้ provider ของโมเดลใหญ่ ถ้าข้อมูลห้ามออกนอกเครื่อง ให้สอนด้วยข้อมูลตัวอย่าง

## 🔄 ทำงานอย่างไร

```mermaid
flowchart LR
  A["<b>1. เรียนรู้</b><br/>โมเดลใหญ่<br/>ลอง วัด เทียบ ใน ./lab"] --> B["<b>2. ส่งต่อ</b><br/>โมเดลใหญ่วางแผน<br/>โมเดลเล็กสอบผ่าน แล้วล็อกแผน"]
  B --> C["<b>3. ทำ</b><br/>โมเดลเล็กทำทีละ task"]
  C <--> D{"script ตรวจ"}
  D -- "ข้อมูลชุดใหม่ (repeat)" --> C
  D -- "ติดจริงๆ" --> B
```

| ปัญหาของโมเดลเล็ก | วิธีที่ kit นี้ใช้ |
|---|---|
| หลุดโฟกัสเมื่อข้อความยาว | ส่งให้ทีละ task เฉพาะข้อมูลที่ต้องใช้ |
| บอกว่าเสร็จทั้งที่ยังไม่เสร็จ | script รันคำสั่งตรวจและอัปเดตสถานะเอง |
| เดาเมื่อข้อมูลไม่พอ | ต้องสอบผ่านก่อนเริ่ม รวมข้อที่คำตอบคือ "แผนไม่ได้บอก" |
| วนแก้แบบเดิม | จำกัดจำนวนครั้งและเวลา ให้คำใบ้ทีละข้อ แล้วหยุดเรียกโมเดลใหญ่ |
| แก้ไฟล์ที่ไม่เกี่ยว | แก้ได้เฉพาะไฟล์ที่แผนอนุญาต ไฟล์เกินถูกกักไว้ |

## 🚀 เริ่มใช้

### 1. ติดตั้ง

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

### 2. สั่งงาน

เปิดโปรเจกต์ใน Build mode เลือกโมเดลใหญ่ แล้วพิมพ์:

```text
/llm-manager merge ไฟล์ CSV ใน data/ เป็น report เดียว ห้ามแก้ source file
/llm-worker
```

| คำสั่ง | ใครทำ | หน้าที่ |
|---|---|---|
| `/llm-manager <งาน>` | โมเดลใหญ่ | วางแผน สอบ ล็อก แล้วหยุด |
| `/llm-manager แล้วรันเลย: <งาน>` | โมเดลใหญ่ → เล็ก | ทำรวดเดียวจนจบ |
| `/llm-manager เรียนรู้: <วิธีที่ทำอยู่>` | โมเดลใหญ่ | ลองใน lab แล้วเก็บวิธีที่ดีที่สุดเป็นเครื่องมือ |
| `/llm-worker [โฟลเดอร์แผน]` | โมเดลเล็ก | ทำตามแผนที่ล็อกแล้ว |
| `/llm-worker ทำซ้ำกับข้อมูลชุดใหม่` | โมเดลเล็ก | เปิดแผนเดิมอีกครั้ง ไม่ต้องวางแผนหรือสอบใหม่ |
| `/llm-setting [สิ่งที่อยากปรับ]` | โมเดลที่เลือกอยู่ | ตั้งระดับ เวลา และจำนวนรอบ |
| `/llm-help [คำถาม]` | โมเดลที่เลือกอยู่ | ถามวิธีใช้ |

บอก 3 อย่างนี้จะแทบไม่ถูกถามกลับ: **เป้าหมาย**, **แบบไหนคือเสร็จ** และ **สิ่งที่ห้ามแตะ** ถ้าไม่เรียกคำสั่งเหล่านี้ OpenCode จะทำงานตามปกติ

> ⚠️ **รุ่นทดลอง 0.8.0** ทดสอบบน Windows เท่านั้น โมเดลเล็กรันคำสั่งบนเครื่องได้จริง ควร commit หรือสำรองงานก่อนใช้

<details>
<summary><b>งานใหญ่: เปิด 2 หน้าต่าง และอ่านสถานะสด</b></summary>

> 🪟 **วิธีใช้งานที่แนะนำ (เปิด OpenCode 2 หน้าต่าง):**
> 1. **สร้างโฟลเดอร์งาน** แล้วเปิด OpenCode ในโฟลเดอร์นั้น **2 หน้าต่าง**
> 2. **หน้าต่างที่ 1 (Manager):** เลือกโมเดลใดก็ได้ *(แนะนำ flagship เช่น Claude, GPT หรือ Gemini 4)* แล้วสั่ง `/llm-manager` เพื่อวางแผนตารางงานทั้งหมด, เตรียม `tools/`, สอบ `exam` และ `seal` ให้เสร็จ
> 3. **หน้าต่างที่ 2 (Worker):** พอแผนล็อกเรียบร้อยแล้ว ให้สั่ง `/llm-worker` เพื่อรันงานตามแผนจนจบ (แยกหน้าต่างกันทำให้ดู log สดได้สะดวกและไม่ปน context กัน)

งานสำคัญใช้ `/llm-manager เต็ม: <งาน>` เพื่อสอบครบทุกรอบ ค่าเริ่มต้นสอบรอบเดียว

> 📺 **Live status ของน้อง (`work`):** `🚀` เริ่ม task · `📅`/`⏱️` ETA เสร็จกี่โมง (อัปเดตทุก 15 วิและทุกครั้งที่ task จบ/retry/rewind พร้อม log ลง `.local_llm/eta.json` และ `eta.log`) · `⏳` รอตอบ · `⌛` ยังค้างอยู่ที่ step เดิม · `💬` กำลังตอบ · `🔧` กำลังเรียก tool · `📊` สรุป token/เวลา · `✅` ผ่าน · `❌` ไม่ผ่าน

</details>

## 🧪 สอน workflow ของคุณ

สอน workflow ของคุณให้โมเดลใหญ่ แล้วให้มันทดลองใน `./lab` จนได้เครื่องมือที่พิสูจน์แล้วว่าดีกว่าเดิม:

```text
/llm-manager เรียนรู้: หาจังหวะในไฟล์ signal.csv ตอนนี้ใช้จุดที่สูงสุด อยากให้ตรงกว่านี้ ตัวอย่างงานที่ดีอยู่ใน good/
```

```text
เรียนรู้ → ลองทำแบบเดิม → สร้างตัววัด → แก้ทีละเรื่อง ⇄ วัดและเทียบ → ทดสอบกับข้อมูลใหม่ → tools/ หรือ snippet
```

ผลจริงจาก sample lab ใน repo นี้:

| attempt | gates | error | result |
|---|---|---|---|
| 01_baseline | pass | 1.1 | ok |
| 02_centre | pass | 0.085 | **BEST** |
| 03_fewer_samples | FAIL | - | หาจังหวะไม่ครบ |

- **ตัววัดต้องพิสูจน์ตัวเองก่อน:** งานดีต้องผ่าน งานเสียต้องตก และวัดซ้ำต้องได้ค่าเดิม
- **ดีขึ้นจริง ไม่ใช่บังเอิญ:** รันซ้ำ 3 ครั้ง ผลต่างต้องมากกว่าความแกว่ง และบอกงานที่แย่ลงด้วย
- **แก้เกณฑ์ให้ตัวเองชนะไม่ได้:** แก้ตัววัดหรือตัวอย่างเมื่อไร ผลเก่าใช้เทียบไม่ได้ทันที
- **ต้องผ่านข้อมูลที่ไม่เคยใช้จูน** และไม่มี path ของเครื่องคุณในโค้ด จึงได้เข้า `tools/` และไม่เขียนทับไฟล์เดิมจนกว่าคุณจะอนุมัติ
- **งานใน Maya หรือ Unreal ที่เปิดอยู่:** agent ทำเองแล้วส่งผลมาให้ lab วัดด้วย `--outputs`
- **เรื่องรสนิยม:** lab วัดไม่ได้ เปิดเทียบเองใน `lab/<ชื่อ>/outputs/`

ลอง sample: `python examples/workflow_lab/make_workflow_lab.py <โฟลเดอร์>` โปรแกรมค้นหาจะข้ามโฟลเดอร์ lab เพราะมีไฟล์ `.ignore` กันโมเดลเล็กเจอเฉลย

### ส่งต่อให้โมเดลเล็ก

ได้เครื่องมือแล้ว สั่งต่อได้เลย:

```text
/llm-manager ใช้เครื่องมือที่เรียนรู้ไว้ทำแผน จะทำซ้ำกับข้อมูลชุดใหม่ทุกสัปดาห์
```

โมเดลใหญ่เขียนแค่ตัวตรวจอิสระ 1 ไฟล์ ที่เหลือ `lab handover` ทำให้ในคำสั่งเดียว:

1. **ซ้อมในสำเนา** ไม่แตะไฟล์จริง และดูว่าเครื่องมือเขียนเฉพาะไฟล์ที่แจ้ง
2. **ลองหลอกตัวตรวจ** ลบผล ตัดครึ่ง เปลี่ยนตัวเลข ถ้าตัวตรวจจับไม่ได้ จะไม่สร้างแผนให้
3. **ลองกับข้อมูลชุดอื่น** จากตัวอย่างใน lab และต้องไม่รับผลของชุดเก่า
4. **สอบโมเดลเล็ก แล้วล็อกแผน**

ใช้ได้กับงานที่เครื่องมือเดียวทำจบ งานหลายขั้นยังวางแผนแบบปกติ

### งานเดิม ข้อมูลใหม่

วางไฟล์ชุดใหม่แทนที่เดิม แล้วสั่ง `/llm-worker ทำซ้ำกับข้อมูลชุดใหม่` หรือรันเองโดยไม่เปิดโมเดลใหญ่:

```text
python -X utf8 local_llm.py repeat <แผน>
python -X utf8 local_llm.py work <แผน> --all
```

แผนจะใช้ซ้ำได้เมื่อคำสั่งตรวจวัดความสัมพันธ์ในข้อมูล เช่น ยอดรวมตรงกับต้นทาง ไม่ใช่เทียบกับตัวเลขของชุดแรก บอกตั้งแต่ตอนวางแผนว่า "จะทำซ้ำกับข้อมูลชุดใหม่"

## 🎚️ ระดับการช่วยเหลือ

**ค่าเริ่มต้น: `agentic` = 35:55:10** (รันของสำเร็จ : ตัดสินใจจากคำใบ้ : คิดวิธีเอง นับเป็นจำนวน task)

| ระดับ | สัดส่วน | บังคับ workflow | โมเดลเล็กทำอะไร | เหมาะกับ |
|---|---|---|---|---|
| `auto` Full automatic | 80:20:0 | **ทุกขั้น** | รันสคริปต์ตามลำดับแล้วตรวจผล | งานซ้ำ งานเสี่ยง งานที่ต้องได้ผลเหมือนเดิม |
| `agentic` ⭐ Agentic automation | 35:55:10 | **เฉพาะกรอบ** | ทำตามลำดับ task แต่เลือกค่าและวิธีแก้เองจากคำใบ้ | งานทั่วไป |
| `subagent` คิดและลงมือเอง | 10:30:60 | **ไม่บังคับวิธี** | รับเป้าหมาย ข้อห้าม และเกณฑ์ตรวจ แล้ววางขั้นตอนเอง | งานสำรวจ งานแก้บั๊ก งานที่มีหลายคำตอบ |

**สั่งเฉพาะงานนี้**

```text
/llm-manager ระดับ auto: รวม CSV ใน data/ เป็น report เดียว
/llm-manager ระดับ subagent: หาสาเหตุที่ export ช้าแล้วแก้
```

**ตั้งเป็นค่าประจำ**

```text
/llm-setting โฟลเดอร์นี้ใช้ระดับ auto
/llm-setting ตั้งสัดส่วนของฉันเป็น 50:40:10
```

- **เหมือนกันทุกระดับ:** script เป็นคนตรวจผล, แก้ได้เฉพาะไฟล์ที่อนุญาต, จำกัดจำนวนรอบ และงานที่ย้อนกลับไม่ได้ต้องใช้สคริปต์ที่ทดสอบแล้ว
- **สัดส่วนหลุดเป้าเกิน 1 task:** `auto` และ `agentic` จะ `seal` ไม่ได้จนกว่าจะปรับแผนหรือระบุเหตุผล ส่วน `subagent` และแผนที่ต่ำกว่า 5 task แค่เตือน
- **สิ่งที่ต้องแลก:** ยิ่งให้คิดเอง งานยิ่งช้าและพลาดรอบแรกบ่อยขึ้น
- **คนละเรื่องกับโหมดเร็ว/เต็ม** ซึ่งคุมความเข้มของการสอบ ใช้ร่วมกันได้: `/llm-manager เต็ม ระดับ auto: <งาน>`
- ตัวเลขของ `auto` และ `subagent` เป็นค่าตั้งต้น ยังไม่ได้วัดเปรียบเทียบกับหลาย model

## 🤝 ใครเป็นใคร

**คุณ** เป็นเจ้าของเป้าหมาย **โมเดลใหญ่** เตรียมงานและคอยช่วย **โมเดลเล็ก** ลงมือ และ **script** ตัดสินว่าผ่านหรือไม่

ให้นึกถึงโมเดลใหญ่กับโมเดลเล็กเหมือนคนสองคนที่ทำงานด้วยกัน จะมองเป็นคู่ไหนก็ได้:

- **Senior / Junior**
- **พี่ใหญ่ / น้องเล็ก**
- **โค้ชหรือเทรนเนอร์ / ผู้ฝึกฝน**
- **ผู้จัดการ / ผู้รับผิดชอบงาน**

ทั้งหมดเป็นคำเปรียบเปรยของความสัมพันธ์เดียวกัน ไม่ใช่โหมดหรือตำแหน่งที่ต้องเลือก และไม่ผูกกับระดับการช่วยเหลือ

| ฝ่ายแรก: โมเดลใหญ่ | ฝ่ายหลัง: โมเดลเล็ก |
|---|---|
| ทำให้ดูและเตรียมเครื่องมือ | ลงมือทำงานจริง |
| บอกเป้าหมาย ขอบเขต และข้อห้าม | ตัดสินใจเองภายในขอบเขตนั้น |
| ให้คำใบ้เมื่อติด ไม่เฉลยและไม่แย่งทำ | ลอง วัดผล แล้วปรับจนผ่าน |
| ดูผลแล้วปรับวิธีสอนรอบถัดไป | รายงานผลตามจริง |

ระดับ `auto`, `agentic` และ `subagent` ปรับแค่ว่า**ให้โมเดลเล็กตัดสินใจเองมากน้อยแค่ไหน** ความสัมพันธ์ยังเหมือนเดิม

**คุณควรสั่งอย่างไร**

| สถานการณ์ | สิ่งที่ทำ |
|---|---|
| งานเสี่ยง หรือต้องได้ผลเหมือนเดิม | `/llm-manager ระดับ auto: <งาน>` |
| งานทั่วไป | `/llm-manager <งาน>` |
| ยังไม่รู้วิธีที่ดีที่สุด | `/llm-manager ระดับ subagent: <งาน>` |
| น้องพลาดบ่อย | ให้พี่เพิ่มคำใบ้หรือซอยงานก่อน ถ้ายังพลาด ค่อยเปลี่ยนเป็น `auto` |
| น้องผ่านรอบแรกเกือบหมด | ให้คิดเองเพิ่ม เช่น `/llm-setting ตั้งสัดส่วนเป็น 25:55:20` |
| มีวิธีทำอยู่แล้ว อยากให้ดีขึ้นและใช้ซ้ำได้ | `/llm-manager เรียนรู้: <วิธีที่ทำอยู่ และอยากให้อะไรดีขึ้น>` |
| งานขึ้น `[~]` | เปิดดูแล้วตัดสิน เพราะเรื่องรสนิยมเป็นของคุณ |
| งานขึ้น `BLOCKED` | เรียก `/llm-worker` ด้วยโมเดลใหญ่ ให้พี่ช่วยน้อง |

**สิ่งที่คุณไม่ควรยกให้ใคร:** กำหนดว่าแบบไหนคือเสร็จ, อนุญาตเรื่องที่ย้อนกลับไม่ได้ และตัดสินงานสร้างสรรค์

> ไฟล์ที่ agent อ่านใช้คำเดียวคือ **coach / worker** เพื่อไม่ให้โมเดลเล็กสับสน `/llm-manager` เพิ่มบทบาทนี้ใน `AGENTS.md` ของโปรเจกต์ให้ โดยไม่แตะข้อความเดิมของคุณ

## 🛠️ เมื่อโมเดลเล็กติด

เมื่อ check ไม่ผ่าน ระบบ escalate ตามลำดับ:

1. **Playbook:** inject เฉพาะ fix ที่ match กับ error ที่รู้จักแล้ว เช่น encoding
2. **คำใบ้:** รอบละ 1 ข้อ เริ่มจากคำถามชี้จุด แล้วช่วงที่แคบลง ถ้าไม่มีคำใบ้ ให้ local LLM debug เอง
3. **Fallback:** เปลี่ยนไปใช้ approach สำรอง (ถ้า plan เตรียมไว้)
4. **Blocked:** ครบ 3 attempts แล้วหยุด flagship ช่วยได้ 2 ครั้งต่อ task ครั้งแรกเขียนสคริปต์ที่วัดข้อมูลให้เห็นปัญหา ครั้งที่สองทำตัวอย่างด้วยข้อมูลชุดอื่น

Human-in-the-loop เฉพาะเมื่อ local LLM แก้ protected file, connect model ไม่ได้ หรือ repair ครบแล้วยัง fail

## 📚 อ้างอิง

<details>
<summary><b>เทียบกับ subagent ทั่วไป</b></summary>

| ประเด็น | 🔀 Subagent ทั่วไป | 🤖 local-llm-plan-kit |
|---|---|---|
| **การวางแผนและตรวจความเข้าใจ** | สั่งแล้วลงมือเลย ไม่มีด่านทดสอบว่าเข้าใจโจทย์จริง | Flagship แตก task + สอบ `exam` (`cause_effect` + `why`) + `seal` ด้วย hash ก่อนเริ่ม |
| **เกณฑ์คำว่า "เสร็จ"** | เชื่อคำรายงานของโมเดลเอง | Script รัน check command และอัปเดต `STATE.md` เอง |
| **การคุมบริบท (Context)** | Context โตไปเรื่อยๆ เสี่ยงหลุดโฟกัส | ส่งเฉพาะ task packet เลือกได้ทั้ง `session: fresh` และ `session: continue <key>` พร้อม auto-reset เมื่อเกินงบ |
| **ความปลอดภัย** | อาศัยคำสั่งใน prompt เป็นหลัก | จำกัดสิทธิ์ใน agent file, ห้าม `sleep`/`Start-Sleep`, กักไฟล์นอก `May change` เข้า `.local_llm/quarantine/`, ดัก `stale_output` และตรวจ `forbidden_change` |
| **เมื่อพลาดหรือเหตุผลบิดเบือน** | มักวนแก้ลูปเดิมหรือให้คนเข้ามาแก้ขัด | Playbook → Fallback → `on_fail_rewind` (ย้อนซ่อมต้นเหตุทั้งช่วง) → `[?]` `BREAKDOWN` → `BLOCKED` |
| **ความโปร่งใสระหว่างรัน** | เห็นแค่ตอนจบหรือข้อความยาวเหยียด | Live polling แสดงชื่อโมเดล, step ปัจจุบัน, ลดบรรทัดซ้ำ และเส้นคั่นอ่านง่าย |
| **ต้นทุนและความเร็ว** | ใช้โมเดลใหญ่ทำงานซ้ำๆ เปลือง token/cost | Flagship วางแผนครั้งเดียว แล้วให้ local LLM รันงานจริงด้วย cost ต่ำ |

> *"Subagent ทั่วไป" ในตารางนี้คือการส่งงานให้ agent อื่นตรงๆ ไม่ใช่ระดับ `subagent` ของ kit ซึ่งยังมี script ตรวจผลและจำกัดไฟล์เหมือนทุกระดับ*
>
> *Subagent เหมาะกับงานสั้นๆ ที่โมเดลใหญ่ทำเองได้ทันที ส่วน `local-llm-plan-kit` สร้างมาเพื่อให้โมเดลเล็กทำงานหลายขั้นตอนได้แม่นยำ ตรวจสอบได้จริง และไม่หลุดลูปจนคนต้องเข้ามาแก้ขัดบ่อยๆ*

</details>

<details>
<summary><b>ความสามารถอื่น: ข้อสอบ, ลด context, งานสร้างสรรค์, สถิติ และ A/B test</b></summary>

#### Pre-flight exam

Question 8 types: `recall`, `paraphrase`, `fallback`, `forbidden`, `missing`, `near_miss`, `order`, `cause_effect`

Grading เป็น deterministic เทียบกับ answer key ตรงๆ ไม่ใช้ LLM-as-a-judge และมี reserve question bank กัน plan ที่ overfit กับข้อสอบ

#### Context diet

`diet` ตัด line ที่ไม่จำเป็นออกจาก task packet แล้ว re-run exam ถ้า score ตกจะใส่คืน

#### Creative mode

Flagship กำหนด art direction, constraints และ decision rules ไว้ก่อน จากนั้น local LLM brainstorm ไอเดีย script เลือกด้วย scoring แล้วค่อย execute ส่วนเรื่อง taste รอคุณ review ตอนจบ โดยไม่ block task อื่น

#### Learning ledger & Reusable Probe KB

Script log ทั้งฝั่ง Manager และ Worker ไว้ 2 ชั้นเพื่อให้ `llm-manager` วางแผนฉลาดขึ้นและไม่ต้อง probe ซ้ำข้ามโปรเจกต์ โดยไม่รั่วข้อมูลลับ:
- **ส่วนตัวในแผน (`<plan>/.local_llm/`):** เก็บครบทั้ง `ledger.jsonl` (รวม error text และคำอธิบายของโมเดลสำหรับเติม `playbook.json`) และผลรัน `probes.jsonl`
- **แชร์ข้ามทุกแผน (`~/.local/share/local_llm/`):**
  - `ledger.jsonl` / `lessons.md`: เก็บเฉพาะตัวเลข หมวดหมู่ ชื่อโมเดล **Manager (`manager_model`)** และเวลาเตรียมของทั้งหมด (`work_sec` หักเวลารอผู้ใช้ตอบข้าม turn, แยกย่อย `probe_sec` และ `verify_sec` จากการสอบ `exam`/`stress`/`diet`/`bench`) เทียบกับอัตราผ่านรอบแรกของ Worker
  - `probes.jsonl` / `kb.md` / `snippets/<topic>/<key>.<ext>`: คลังความรู้จากการ probe และ **Shared Snippet Bank** ที่ผ่านการรันยืนยันจริง (`exit 0`), ตรวจ syntax อัตโนมัติ, แทนที่ path โปรเจกต์ด้วย `<PROJECT>`, และบล็อก secret/token ก่อนบันทึก ดึงกลับมาใช้ซ้ำได้ทันทีด้วย `probe search` และ `probe export`

`learn` สรุปสถิติเพื่อช่วยเลือก `style` (`script`/`params`/`skeleton`/`steps`/`solve`), ตั้ง `เวลาคาด`, วัดเวลาเตรียมของและคุณภาพการส่งงาน (`Manager -> Worker`), จับ **error ที่เกิดซ้ำบ่อย**, และแสดงหัวข้อในคลังความรู้จากการ probe ที่มีอยู่

| Metric | ความหมาย |
|---|---|
| `work` | เวลาทำงานจริง (ของ Worker: check-in ถึง check-out · ของ Manager: เวลาเตรียมแผนหักช่วงรอมนุษย์ตอบ) |
| `wait` | startup, network latency, queue หรือช่วงรอผู้ใช้ตอบคำถาม |
| `total` | wall-clock time ที่รอจริง |

#### Benchmark

`bench` ทำ A/B test ของ task เดียวกันหลาย variant ใช้ quality เป็น gate แรก fail ครั้งเดียวคือตกรอบ แล้วจึงเทียบ `work` time กับ output tokens

</details>

<details>
<summary><b>ผลเทียบรูปแบบ task: script, skeleton, steps</b></summary>

Setup: qwen4 บน Ollama, reasoning effort `low`, งาน CSV transform

| Variant | สิ่งที่เตรียมให้ | Work time | Runs |
|---|---|---|---|
| `script` | script พร้อมรัน | **4–12s** | 3 |
| `skeleton` | code skeleton + TODO | 17–44s | 3 |
| `steps` | instruction เป็นข้อ | 28–41s | 2 |

Pass ทุก run แต่ sample size ยังเล็ก ตัวเลขจริงขึ้นกับ model และ hardware ของคุณ

**Takeaway:** ยิ่ง local LLM ต้อง generate token น้อย งานยิ่งจบเร็ว แต่ตัวเร็วที่สุดก็ไม่ได้ฝึกการตัดสินใจ เลือกจุดที่พอดีด้วยระดับการช่วยเหลือ

</details>

<details>
<summary><b>CLI ทั้งหมด</b></summary>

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
| `repeat <plan>` | เปิดแผนที่จบแล้วอีกครั้งสำหรับข้อมูลชุดใหม่ ไม่ต้องสอบใหม่ |
| `report <plan>` | ดู timing และจำนวน attempts |
| `review <plan> P1.2 accept` | approve งาน creative |
| `review <plan> P1.2 redo --note "..."` | ส่ง feedback ให้ทำใหม่ |
| `learn` | สรุป lessons จากทุก plan |
| `mix show [plan]` | ดูระดับที่ตั้งไว้ หรือสัดส่วนจริงของ plan |
| `mix check <plan>` / `mix suggest <plan>` | ตรวจสัดส่วน / หา task ที่ควรปรับระดับ |
| `mix set 35:55:10 --scope user\|project\|plan` | ตั้งสัดส่วน หรือใส่ชื่อระดับแทนตัวเลข |
| `config list` / `config set KEY VALUE --scope user\|project` | ดูหรือเปลี่ยนค่าตั้งต่างๆ |
| `lab new NAME` / `lab check <lab>` | สร้าง lab / พิสูจน์ตัววัด |
| `lab add <lab> NAME --why "..."` / `lab run <lab> 02` | เพิ่มวิธีใหม่ / รัน วัด และเทียบ |
| `lab compare <lab>` | ดูตารางเทียบล่าสุด |
| `lab promote <lab> 02 --to tools/x.py` | ทดสอบกับข้อมูลใหม่ แล้วเก็บเป็นเครื่องมือ |
| `lab handover <lab> --run ... --check ...` | ซ้อม พิสูจน์ตัวตรวจ สร้างแผน สอบ และล็อกในคำสั่งเดียว |
| `agents <plan>` / `agents <plan> --remove` | เพิ่มหรือเอาบล็อกบทบาทใน `AGENTS.md` ออก |

ดู command ทั้งหมดด้วย `--help`

</details>

<details>
<summary><b>การตั้งค่า</b></summary>

ใช้ `/llm-setting <สิ่งที่อยากปรับ>` ให้ agent ตั้งให้ หรือใช้ `config set` เอง ชั้นบนชนะชั้นล่าง:

| ชั้น | เก็บที่ | ตั้งได้ |
|---|---|---|
| แผน | บรรทัด `LEVEL` ใน `STATE.md` | ระดับและสัดส่วนเท่านั้น |
| โฟลเดอร์ | `<project>/.local_llm/settings.json` | ระดับ เวลา จำนวนรอบ งบ token และ model ที่คุณอนุญาตแล้ว |
| ผู้ใช้ | `~/.config/opencode/skills/llm-worker/config.json` | ทุกค่า ไม่หายเมื่อ update |

ระดับโฟลเดอร์ตั้ง `allowed_models`, `agents`, `ledger_dir`, `ignore_dirs` และ `exam.pass_percent` ไม่ได้ เพราะ repo ที่โหลดมาอาจใช้ลดการป้องกัน

| Key | Default | ความหมาย |
|---|---|---|
| `mix.level` | `agentic` | ระดับการช่วยเหลือ |
| `mix.target` | ว่าง | สัดส่วนที่ตั้งเอง ว่างคือใช้ของระดับนั้น |
| `max_attempts` | 3 | attempts ต่อ task |
| `max_repairs` | 2 | จำนวนครั้งที่ repair plan ได้ต่อ task |
| `max_rewinds` | 1 | จำนวนครั้งสูงสุดที่ task `check` ย้อนกลับ (`on_fail_rewind`) ไปซ่อมต้นเหตุอัตโนมัติ |
| `time_limit.factor` | 4 | timeout = estimate × ค่านี้ |
| `time_limit.min_sec` | 120 | timeout ขั้นต่ำ (วินาที) |
| `exam.stress_repeat` | 3 | จำนวน rounds ของ stress test |
| `ideas` | 3 | จำนวน ideas ต่องาน creative |
| `lab.max_rounds` | 6 | จำนวนวิธีที่ลองได้ใน lab ไม่นับวิธีเดิม |
| `lab.repeat` | 3 | จำนวนครั้งที่รันซ้ำต่อวิธี |

ดูทุกค่าพร้อมที่มาด้วย `config list`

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

</details>

<details>
<summary><b>แก้ปัญหา</b></summary>

| Symptom | Fix |
|---|---|
| `FAIL agents` | รัน `python install.py` อีกครั้ง |
| `FAIL model` | เช็กชื่อด้วย `python install.py --list-models` แล้วเลือกใหม่ |
| `FAIL answer` | เช็กว่า model server online อยู่ |
| `plan is not sealed` / `plan changed` | ให้ flagship re-test และ seal ใหม่ |
| `BLOCKED` | อ่าน `BLOCKED.md` ใน plan folder |
| `FAIL mix` ตอน `seal` | สัดส่วนหลุดเป้า รัน `mix suggest <plan>` หรือตั้งสัดส่วนของแผนพร้อมเหตุผล |
| `bench needs git on PATH` | ติดตั้ง git เพราะ `bench` ต้องแยกสำเนาออกจาก project ที่เป็น git |
| `a plan is running now` | รอ plan จบก่อน install หรือ uninstall |
| `wait` สูง | bottleneck อยู่ที่ network หรือ server ไม่ใช่ plan |

</details>

<details>
<summary><b>Update และ uninstall</b></summary>

```text
python install.py                      update
python install.py --status             ดู version และไฟล์ที่ถูก modify
python install.py --uninstall          uninstall แต่เก็บ ledger และ backups
python install.py --uninstall --purge  uninstall พร้อมลบ ledger และ backups
```

ไฟล์ที่ถูก overwrite จะ backup ไว้ที่ `~/.config/opencode/backups/` ถ้า install fail กลางทางจะ rollback ให้ และไม่แตะ plan ใน project ของคุณ

**Update จาก 0.1.0:** skill เปลี่ยนชื่อจาก `plan-for-local` และ `run-local-plan` installer ย้าย config ให้และลบโฟลเดอร์เก่าหลัง backup

</details>

<details>
<summary><b>โครงสร้างโปรเจกต์</b></summary>

```text
AGENT_INSTALL.md         install guide สำหรับ agent
install.py               install / update / uninstall
config.example.json      default config
agents/                  permission ของ local LLM แต่ละ role
commands/                /llm-manager, /llm-worker, /llm-setting และ /llm-help
skills/llm-manager/      planner skill + templates
skills/llm-worker/       executor skill + CLI
skills/llm-setting/      settings playbook
skills/llm-help/         help skill
examples/lab/            sample plan 8 tasks (ระดับ agentic) + bench variants
examples/workflow_lab/   sample lab: ลอง วัด เทียบ และเก็บเครื่องมือ
examples/benchmark/      ตัวรัน benchmark, ผลดิบ และตัวสร้างกราฟ
tests/                   installer + benchmark tests
```

</details>

<details>
<summary><b>สำหรับผู้พัฒนา</b></summary>

```text
python -X utf8 -m unittest discover tests
cd skills/llm-worker/scripts
python -X utf8 -m unittest test_local_llm test_lab
```

Unit tests ไม่เรียก model จริง ตัวเลขและกราฟ benchmark ในหน้านี้สร้างด้วย `python examples/benchmark/report.py build` ห้ามแก้มือ ห้าม commit `opencode.jsonc` หรือ `config.json` ของคุณ เพราะอาจมี API key

</details>

## 🔒 ความปลอดภัยและข้อมูลส่วนตัว

- **Sandbox ไม่สมบูรณ์:** file tools เขียนนอก project ไม่ได้ แต่ script ที่ local LLM เขียนเองยังทำได้
- **Protected files:** detect หลังไฟล์ถูกแก้แล้ว ระบบ stop ให้ แต่ไม่ rollback
- **ไฟล์ชั่วคราวอยู่ใน project:** ทุกอย่างอยู่ใน `<project>/.tmp/llm/` เป็นข้อความที่เปิดอ่านได้ ไม่เขียนลง `%TEMP%` เพื่อไม่ให้ดูเหมือนมัลแวร์ มี `.gitignore` ในตัว และลบไฟล์ของ kit ที่เก่ากว่า 7 วันเมื่อรัน `work` ถ้าโปรแกรมป้องกันไวรัสยังบล็อก ให้ขอผู้ดูแลระบบอนุญาต
- **ข้อสอบและผล lab:** กัน local LLM เจอโดยบังเอิญได้ แต่ไม่กันการจงใจเปิด `read` และ `edit` ถูกปฏิเสธ และการค้นทั้งโฟลเดอร์จะข้ามไป แต่ `grep` ที่ระบุชื่อไฟล์ตรงๆ และ shell command ยังเห็นได้ เพราะ OpenCode ตั้งสิทธิ์ `grep` ตาม path ไม่ได้
- **lab ทำงานกับสำเนา แต่ไม่ใช่ sandbox:** สคริปต์ที่ใส่ path จริงยังแก้ไฟล์จริงได้ lab ปฏิเสธโค้ดที่เขียน path ของเฉลยตรงๆ แต่จับโค้ดที่ตั้งใจซ่อน path ไม่ได้
- **Fail-safe permissions:** ถ้า agent file หายหรือถูกแก้ tool จะไม่เรียก model
- **Data flow:** เนื้อหางานถูกส่งไปยัง provider ของ flagship และ model ที่คุณเลือกเป็นตัว execute
- **Local ledger:** สถิติรวมอยู่ที่ `~/.local/share/local_llm` เก็บ metrics, task type และชื่อ model ส่วน error log อยู่ใน plan folder
- **OpenCode config:** installer ไม่อ่านและไม่แก้ `opencode.json(c)`

## ⚠️ ข้อจำกัดที่รู้แล้ว

- Exam 100% แปลว่าเข้าใจ plan ไม่ได้ guarantee ว่างานจะสำเร็จ
- Quality ของ output เชื่อได้เท่ากับ check command ใน plan
- Benchmark หน้าแรกมาจากงาน 1 แบบ โมเดล 1 คู่ และเครื่อง 1 เครื่อง ส่วนโมเดลเล็กลำพังมีแค่ 4 รอบ
- End-to-end ตั้งแต่ 0.5.0 ทดสอบกับ sample plan 8 tasks ระดับ `agentic` 1 รอบ กับ 1 model ผ่านรอบแรกทุก task ระดับ `auto` และ `subagent` ยังไม่ได้ทดสอบกับ model จริง
- Workflow lab ทดสอบกับ sample และงานรวมยอดจากตาราง ยังไม่ได้ทดสอบ `--outputs` กับ Maya หรือ Unreal จริง
- การให้คำใบ้ทีละขั้นและ auto-repair ทดสอบด้วย unit tests เท่านั้น เพราะ sample plan ไม่มี task ที่พลาด
- ยังไม่ได้ทดสอบบน macOS และ Linux

## 📄 License

[MIT](LICENSE)

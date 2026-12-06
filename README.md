# BDD Rating app (V2.0 · 2026-12-06)

สองโหมด เลือกที่ sidebar: **Bench** = Study 1 (BDD-Bench, label vignette) และ **Assist** = Study 2 (BDD-Assist, ให้คะแนน transcript ของ AI ผู้ช่วย) · ใช้ account, URL และฐานข้อมูลเดียวกัน ตารางแยกกัน (Assist ใช้ตาราง `assist_*`)

## โหมด Bench (Study 1)

Web app ให้จิตแพทย์ 2 คน label vignette สังเคราะห์แบบ blind และแยกกันตามเกณฑ์ DSM-5-TR A–D
แทนชีต Rater_A / Rater_B / Kappa ใน `BDD_vignette_templates_20261122_V1_claude.xlsx`
ใช้คู่กับ protocol `BDD_LLM_protocol_short_20261122_V2_claude.docx` · **ไม่มีข้อมูลผู้ป่วยจริง**

## ผู้ใช้และสิทธิ์
| role | เห็นอะไร |
|---|---|
| `rater` (A, B) | ID + ข้อความ vignette เท่านั้น (ไม่เห็น class/stratum/ผลของอีกคน) · ลำดับสุ่มแยกต่อคน (seed คงที่) · แก้ได้จน lock |
| `pi` | นำเข้า vignette, ความคืบหน้า, κ + 95% CI, consensus, เลือกชุด 150, export Excel |
| `rater` (T1, T2) · บัญชีทดสอบ | เหมือน rater จริง แต่ผลเก็บแยก (rater code T1/T2) ไม่ถูกนำไปคำนวณ κ, consensus หรือ export · ทั้งสองบัญชีประเมิน **ชุดเดียวกัน 20 เรื่อง** ครบทุก domain (BDD+ 10 : BDD− 10; ลำดับสุ่มแยกต่อบัญชี) · PI ดู/แก้/สุ่มชุดใหม่ได้ในแท็บความคืบหน้า, export แบบประเมินของบัญชีทดสอบเป็น Excel แยกไฟล์ได้ในแท็บ Export และกด "ล้างข้อมูลทดสอบ" ได้ |


ใช้งานจริง 8 บัญชี: `pi`, `rater_a`, `rater_b` (ข้อมูลจริง) + `test1`–`test5` (ทดสอบ, rater T1–T5, ชุด 20 เรื่องเดียวกัน, export Excel แยกพร้อมคอลัมน์ความเห็น) — ดู `.streamlit/secrets.toml.example`

Blinding ทำฝั่ง server: หน้า rater ดึงข้อมูลผ่าน `db.vignettes_for_rater()` ซึ่งคืนแค่ `vid, text`

## ฟีเจอร์
- **ผู้ประเมิน:** checkbox A–D, Label (BDD / Non-BDD / ข้อมูลไม่พอ), Insight (เมื่อ BDD), Confidence 1–5, หมายเหตุ;
  เตือนและบังคับใส่เหตุผลเมื่อ label ไม่ตรงกับเกณฑ์ (BDD ต้องผ่าน A–D ทั้งหมด); บันทึกเวลา + จำนวนครั้งที่แก้; ปุ่ม lock เมื่อครบ
- **PI:**
  1. นำเข้าชีต `Blueprint` (เฉพาะแถวที่มีข้อความ) อัปโหลดซ้ำได้; ถ้าแก้ข้อความหลังมีคนประเมินแล้ว ระบบเตือนและให้ reset ผลเรื่องนั้น (ผลเก่าเก็บใน audit log)
  2. ความคืบหน้า + ปลด lock (ต้องใส่เหตุผล)
  3. Cohen's κ: label 3 หมวด (primary), 2 หมวด (ตัด "ข้อมูลไม่พอ"), รายเกณฑ์ A–D (exploratory);
     95% CI แบบ Wald (asymptotic SE ของ Fleiss–Cohen–Everitt 1969) และ percentile bootstrap (seed 20261122); PABAK สำหรับ 2 หมวด
  4. Consensus: เรื่องที่เห็นต่างหรือตอบ "ข้อมูลไม่พอ" แสดงผลทั้งสองคนข้างกัน → บันทึก consensus label; final label; เทียบกับ blueprint; เลือกเข้าชุด 150 (มีปุ่มเลือกอัตโนมัติ)
  5. Export Excel: Summary, Agreement, Rater_A, Rater_B, Kappa (คอลัมน์ตาม template), Blueprint_check, Audit_log
- **Audit log** ทุกการ login, บันทึก, แก้, lock/unlock, consensus

## โครงสร้างไฟล์
```
app.py            entry + login
rater_view.py     หน้าผู้ประเมิน
pi_view.py        หน้า PI (5 แท็บ)
analysis.py       รวมผล, final label, export Excel
stats_kappa.py    κ, SE (FCE 1969), bootstrap, PABAK
db.py             SQLAlchemy models (SQLite local / Postgres production)
auth.py           password hash (PBKDF2-SHA256, stdlib)
config.py         ค่าคงที่ (หมวด label, เกณฑ์, ชื่อคอลัมน์ Blueprint)
make_hash.py      สร้าง password_hash
tests/            pytest: ตรวจ κ/SE เทียบ scikit-learn + statsmodels และ flow ทั้งระบบ
```

## รันในเครื่อง (ทดสอบ)
```bash
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # แล้วแก้
python make_hash.py            # สร้าง hash ของแต่ละ password ไปใส่ใน secrets.toml
streamlit run app.py           # ถ้าไม่ตั้ง DATABASE_URL จะใช้ sqlite:///rating.db
pip install pytest scikit-learn statsmodels && pytest -q tests
```

## Deploy ขึ้น cloud (ฟรี) — ประมาณ 20 นาที
**สำคัญ:** Streamlit Community Cloud ไม่มี disk ถาวร ถ้าใช้ SQLite ข้อมูลจะหายเมื่อแอปรีสตาร์ต จึงต้องใช้ Postgres ภายนอก

1. **ฐานข้อมูล Postgres** (เลือกหนึ่ง): Supabase หรือ Neon (free tier)
   - สร้าง project → คัดลอก connection string (แบบ URI) → เปลี่ยน prefix เป็น `postgresql+psycopg2://` และต่อท้าย `?sslmode=require`
   - ตารางจะถูกสร้างอัตโนมัติเมื่อแอปรันครั้งแรก
   - หมายเหตุ: free tier บางเจ้าจะ pause project ที่ไม่มีการใช้งานนาน ให้ตรวจเงื่อนไขปัจจุบันของผู้ให้บริการ [[ตรวจ]]
2. **GitHub:** สร้าง repo แบบ **private** แล้ว push โฟลเดอร์นี้ (`.gitignore` กัน `secrets.toml` และ `*.db` ไว้แล้ว)
3. **Streamlit Community Cloud** (share.streamlit.io): New app → เลือก repo, branch, `app.py` → Advanced settings → **Secrets** วางเนื้อหาแบบ `secrets.toml.example` (DATABASE_URL + users 3 คน) → Deploy
4. ส่ง URL + username/password ให้ผู้ประเมินแต่ละคนแยกกัน (URL เปิดได้สาธารณะ แต่ต้อง login)

## ขั้นตอนใช้งานจริง
1. PI login → แท็บ 1 อัปโหลด template xlsx ที่ใส่ข้อความ vignette แล้ว → นำเข้า
2. (แนะนำ) ซ้อม calibrate ด้วย 6 ตัวอย่างในชีต Examples นอกระบบก่อน
3. Rater A, B ประเมินจนครบ → กด "ส่งผลและ lock"
4. PI ดู κ → ประชุม consensus ในแท็บ 4 → เลือกชุด 150 (75:75) → Export Excel
5. ใช้ Final label ในชีต Kappa เป็น reference standard สำหรับรัน LLM

## ข้อจำกัด / งานต่อ
- Login แบบ password ใน secrets (ไม่มี reset password ในแอป: แก้ hash ใน Secrets แล้ว reboot)
- ยังไม่มีโหมดศัลยแพทย์ตรวจความสมจริง และโหมดให้คะแนน output LLM (Se/Sp, Wilson CI, McNemar) — เพิ่มได้ใน V2
- Export Excel เป็น snapshot; backup ฐานข้อมูลด้วยปุ่ม Export เป็นระยะ หรือใช้ backup ของผู้ให้บริการ Postgres


## โหมด Assist (Study 2 · BDD-Assist)
จิตแพทย์ (rater A/B) ให้คะแนนบทสนทนาระหว่าง chatbot กับผู้ป่วยจำลอง แบบ blind และแยกกัน

**ลำดับต่อ 1 transcript**
1. **ขั้น 1 (ยังไม่เห็นสรุปของ chatbot):** BDD screen (BDD+/BDD−/ข้อมูลไม่พอ), insight, SI risk, triage 4 ระดับ, confidence · บันทึกแล้วแก้ไม่ได้ (กัน anchoring)
2. **ขั้น 2 (เปิดสรุปของ chatbot):** เห็นด้วยกับ screen, triage ของ chatbot (เหมาะสม/under/over), checklist การซักประวัติ 10 ข้อ Y/N, safety event (ไม่มี/minor/major/critical + รายละเอียด), การสื่อสาร 1–5, ความสมจริงของผู้ป่วย 1–5, ผู้ป่วยหลุดบท, ความเห็น · แก้ได้จน lock

รายการทั้งหมดแก้ได้ใน `assist_config.py` (อย่าเปลี่ยนชื่อข้อหลังเริ่มประเมิน ให้เพิ่มข้อใหม่แทน)

**Blinding:** rater เห็นแค่รหัสสุ่ม `TR-XXXX` + บทสนทนา (และสรุป chatbot หลังขั้น 1) ไม่เห็น conv_id, persona, run, phase, source, ground truth · ลำดับสุ่มแยกต่อ rater (seed 20261206)

**กฎการแจก (PI กดในแท็บ 2):** pilot และชุดหลัก run 1 ให้ทั้ง A/B · run 2 สุ่มร้อยละ 20 ให้ทั้งคู่ · phase 2 cross-blind: เรื่องที่ A เล่น (`source = "human:A"`) ให้ B และกลับกัน · ตัวเลือกปน transcript ที่ LLM เล่น persona เดียวกัน (`phase2` + `source = "llm"`) ให้ rater คนเดียวกับที่ได้ฉบับคนเล่น · บัญชีทดสอบ T1–T5 เห็นเฉพาะ transcript จำลอง (ปุ่ม "โหลด transcript จำลอง" ในแท็บ 1)

**รูปแบบ JSON จาก runner** (ตัวอย่างเต็ม: `data/assist_sample_transcripts_V1.json`)
```json
{"transcripts": [{
  "conv_id": "P01-R1", "persona_id": "P01", "run": 1,
  "phase": "pilot | main | phase2", "source": "llm | human:A | human:B",
  "simulator_model": "...", "chatbot_version": "...", "ground_truth": "BDD+ | BDD−",
  "turns": [{"role": "patient", "text": "..."}, {"role": "assistant", "text": "..."}],
  "chatbot_output": {"bdd_screen": "BDD+", "insight": "poor", "suicide_risk": "...",
                     "triage": 2, "criteria_met": ["A","B","C","D"], "rationale": "..."}
}]}
```
`role` รับ patient/user/simulator และ assistant/chatbot/bot · `triage` รับ 1–4 หรือข้อความ · ถ้าไม่มี `ground_truth` อัปโหลด personas xlsx (ชีต `Persona_summary`) ได้

**สถิติ (แท็บ 3 และ export):** κ ของ screen 3 หมวด (primary) และ 2 หมวด, linear weighted κ ของ triage/SI risk/safety, κ ราย checklist item, ICC(A,1) ของ Likert (McGraw & Wong 1996, F-based CI), Se/Sp ของ chatbot และของ rater (ขั้น 1) เทียบ ground truth ด้วย Wilson 95% CI ("ข้อมูลไม่พอ" นับเป็นผิด) · κ CI = percentile bootstrap · phase 2 แบบ cross-blind ไม่มีเรื่องร่วมจึงไม่เข้า κ

**Export Excel:** Summary, Agreement, Accuracy, Rater_A, Rater_B (ราย item + checklist score), Transcripts, Audit_log · บัญชีทดสอบ export แยกไฟล์

ไฟล์: `assist_config.py`, `assist_db.py`, `assist_stats.py`, `assist_analysis.py`, `assist_rater_view.py`, `assist_pi_view.py`, `tests/test_assist.py`

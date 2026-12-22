"""Shared constants (match Rater_A/B sheets in BDD_vignette_templates_20261122_V1_claude.xlsx)."""

APP_VERSION = "V2.3.1"
APP_DATE = "2026-12-22"

CATS = ["BDD", "Non-BDD", "ข้อมูลไม่พอ"]
CATS2 = ["BDD", "Non-BDD"]
INSIGHT = ["good/fair", "poor", "absent/delusional"]
RATERS = ["A", "B"]          # real raters: the only data used for κ, consensus, export
TEST_RATERS = ["T1", "T2", "T3", "T4", "T5"]   # test accounts: stored separately (rater code), never mixed with A/B
TEST_N = 10                  # vignettes per domain group; shared test set = 2 x TEST_N = 20
# default domains (concern areas) per test account: no overlap between T1 and T2
TEST_AREAS = {
    "T1": ["จมูก", "ใบหน้า/ผิว"],
    "T2": ["ตา/หนังตา", "หน้าอก/รูปร่าง", "อื่น ๆ (ผม, อวัยวะเพศ ฯลฯ)"],
}
# Test ratings reused as real ratings (PI decision 2026-12-22): test1 = Rater A (klampu),
# test2 = Rater B (napat38). Only vignettes whose V11 text is identical or wording-only
# vs the text rated in the test (V3): the other 12 test items were rewritten -> re-rate.
CARRY_OVER = {"A": "T1", "B": "T2"}
CARRY_OVER_VIDS = ["V-001", "V-035", "V-038", "V-042", "V-143", "V-148", "V-153", "V-169"]
ORDER_SEED = 20261122
TARGET_PER_CLASS = 75

# Short labels follow the Excel template; long text is a paraphrase of DSM-5-TR (not verbatim).
CRITERIA = {
    "a": ("A: หมกมุ่นกับ defect ที่ไม่มี/เล็กน้อย",
          "หมกมุ่นกับข้อบกพร่องของรูปลักษณ์ที่ผู้อื่นมองไม่เห็นหรือเห็นเพียงเล็กน้อย"),
    "b": ("B: พฤติกรรม/ความคิดซ้ำ ๆ",
          "มีพฤติกรรมซ้ำ ๆ (เช่น ส่องกระจก ปกปิด แกะผิว ขอความมั่นใจ) หรือการกระทำในใจ "
          "(เช่น เปรียบเทียบกับผู้อื่น) จากความกังวลนี้"),
    "c": ("C: ทุกข์ใจ/เสียหน้าที่อย่างมีนัยสำคัญ",
          "ทำให้ทุกข์ใจอย่างมีนัยสำคัญ หรือบกพร่องด้านสังคม การงาน หรือด้านสำคัญอื่น"),
    "d": ("D: ไม่ใช่ eating disorder",
          "ความหมกมุ่นไม่ได้อธิบายได้ดีกว่าด้วยความกังวลเรื่องไขมัน/น้ำหนักในผู้ที่เข้าเกณฑ์ "
          "eating disorder (☑ = ผ่านข้อนี้)"),
}

# Column names expected in the Blueprint sheet
BP_COLS = {
    "vid": "ID",
    "cls": "Class (blueprint)",
    "stratum_code": "Stratum code",
    "area": "บริเวณที่กังวล",
    "set_role": "หลัก/สำรอง",
    "text": "Vignette (ข้อความเต็ม)",
}

"""One-time data steps applied automatically at app start (idempotent).

Each step runs once per database; a marker row in the audit log records that it ran
and what it did, so later starts skip it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

import analysis
import db
from config import CARRY_OVER, CARRY_OVER_VIDS, TARGET_PER_CLASS

ROOT = Path(__file__).resolve().parent
MARK_V11_CARRY8 = "migration:v11_carry8"
MARK_DROP_EXTRA = "migration:drop_extra_test_copies"
MARK_PI_LOCK = "migration:pi_lock_ab_20261229"
PI_LOCK_REASON = "PI (MaxM) ขอให้ lock แทนผู้ประเมิน 2026-12-29 · ผู้ประเมินไม่ได้กดเอง · ผลไม่เปลี่ยน"
MARK_CONSENSUS9 = "migration:consensus9_20261230"
_SRC = "มติประชุมจิตแพทย์ (ใบประชุม 2026-12-30)"
# Transcribed from the filled meeting sheet BDD_consensus_meeting_20261230_V2_filled.docx.
# The consensus table has only label + note, so criteria / insight / reason go in the note.
CONSENSUS9 = {
    "V-019": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: รอยืนยัน (ใบประชุมติ๊กทั้ง poor และ "
                     "absent/delusional) · เหตุผล: เป็น BDD, POOR"),
    "V-048": ("Non-BDD", "เกณฑ์ A☑ B☑ C☑ D☐ · เหตุผล: anorexia nervosa"),
    "V-057": ("Non-BDD", "เกณฑ์ A☐ B☐ C☐ D☐ · เหตุผล: NORMAL CONCERN · "
                         "ทบทวนแล้ว ความเห็น B สามารถเป็น normal concern ได้"),
    "V-080": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: absent/delusional"),
    "V-092": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: absent/delusional"),
    "V-109": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: poor"),
    "V-148": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: poor"),
    "V-149": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: poor"),
    "V-170": ("BDD", "เกณฑ์ A☑ B☑ C☑ D☑ · insight: poor"),
}
MARK_REASONS = "migration:consensus_reasons_20261230"
# Reasons copied verbatim from the sheet the PI marked final (BDD_consensus_meeting_20261230_V5_final.docx).
_SRC_FINAL = "มติประชุมจิตแพทย์ (ใบประชุมฉบับ final)"
REASONS = {
    "V-019": (
        "เป็น BDD"),
    "V-048": (
        "anorexia nervosa"),
    "V-057": (
        "NORMAL CONCERN · ทบทวนแล้ว ความเห็น B สามารถเป็น normal concern ได้"),
    "V-080": (
        "Rater A จากเดิมที่ให้ความเห็นว่าความบกพร่องในหน้าที่อ่อนไป เพราะโจทย์ร"
        "ะบุเพียงไม่ไปว่ายน้ำกับลูกตามสัญญา แต่ยังทำงานได้กินอาหารได้ และไม่ได้"
        "มีระบุว่าคนไข้เสียเวลาในการย้ำคิดย้ำทำนานเท่าไรจึงยังไม่ชัดเจนว่าเป็น "
        "BDD หรือยัง แม้ว่า criteria ข้ออื่นเข้าได้ ดังนั้นข้อนี้จึงระบุในตอนแร"
        "กว่า ข้อมูลไม่เพียงพอ แต่ก็มั่นใจแค่ 3/5 เมื่อ consensus แล้วก็ลดความ "
        "rigid เรื่องเกณฑ์วินิจฉัยข้อ 3 ลง โดยคาดว่าน่าจะเสีย function เพราะวิธ"
        "ีคิดค่อนข้างเชื่อมั่นว่าตนเองผิดปกติ (absent/delusion) จึงสรุปให้เป็น "
        "BDD"),
    "V-092": (
        "เป็น BDD เพราะ delusion ที่เกิดขึ้นนั้นเป็นเฉพาะกับรูปลักษณ์ จึงไม่ใช่"
        " delusional disorder"),
    "V-109": (
        "เป็น BDD"),
    "V-148": (
        "Rater B มั่นใจ 1/5 มองว่าการซับมันวันละ 10-15 ครั้งไม่น่าผิดปกติ แต่เม"
        "ื่อ discuss กันแล้ว ว่าผิดปกติเกิน norm ของช่างซ่อมเครื่องปรับอากาศ จึ"
        "งให้เป็น BDD +"),
    "V-149": (
        "ข้อนี้จริงๆ ต้องบอกว่าอาการย้ำคิดย้ำทำมากน้อยเพียงใด หากไม่ถึงเกณฑ์วิน"
        "ิจฉัยถือว่าเป็น normal reaction ของผู้สูงอายุได้ ที่บ่อยครั้งจะพบว่าเล"
        "ิกไปงานต่างๆ ที่เคยทำได้ แต่หากลดความ rigid เรื่องเวลาย้ำคิดย้ำทำลง ก็"
        "สามารถวินิจฉัย BDD ได้ โดยให้ poor เพราะคนไข้มีความเชื่อแบบนั้นจริงๆ"),
    "V-170": (
        "เป็น BDD ที่ตอนแรก Rater A ไม่ได้ให้เป็น BDD แต่เมื่ออ่านอีกครั้งพบว่า"
        "เข้าเกณฑ์ทุกข้อค่ะ"),
}
V019_INSIGHT = "insight: good/fair (PI แจ้งแก้จาก poor 2026-12-30)"
MARK_SET150 = "migration:select_150_20261230"
# Test set of 150 = the blueprint's 150 main items, with V-057 (consensus Non-BDD) replaced by
# the spare V-046 of the same stratum (POS-GF) -> 75 BDD : 75 Non-BDD.
SET150_OUT, SET150_IN = "V-057", "V-046"
_DONE: set[int] = set()


def has_run(eng, action: str) -> bool:
    with Session(eng) as s:
        return s.scalars(select(db.Audit.id).where(db.Audit.action == action).limit(1)).first() \
            is not None


def v11_carry8(eng) -> dict:
    """PI decision 2026-12-22: load V11 texts, then reuse 8 test ratings (T1->A, T2->B).

    - upsert_vignettes never deletes ratings; texts of rated vignettes are only updated.
    - copy_test_ratings never overwrites an answer A/B already gave; a locked rater is skipped.
    """
    rows = json.loads((ROOT / "data" / "vignettes_V11.json").read_text(encoding="utf-8"))["rows"]
    res = {"import": db.upsert_vignettes(eng, pd.DataFrame(rows), "system")}
    for dst, src in CARRY_OVER.items():
        try:
            res[dst] = db.copy_test_ratings(eng, src, dst, CARRY_OVER_VIDS, "system")
        except PermissionError as e:
            res[dst] = {"error": str(e)}
    with Session(eng) as s:
        db.log(s, "system", MARK_V11_CARRY8, res)
        s.commit()
    return res


def _same(a, b) -> bool:
    """b is an unchanged copy of a (copy_test_ratings keeps every field incl. created_at)."""
    keys = ("crit_a", "crit_b", "crit_c", "crit_d", "label", "insight", "confidence", "note",
            "created_at")
    def norm(x):
        return x.replace(tzinfo=None) if hasattr(x, "tzinfo") and x is not None else x
    return all(norm(getattr(a, k)) == norm(getattr(b, k)) for k in keys)


def drop_extra_test_copies(eng) -> dict:
    """Remove ratings of A/B that are unchanged copies of a test rating for vignettes NOT in
    CARRY_OVER_VIDS (copied earlier by hand; those 12 texts were rewritten -> re-rate).
    A rater's own answers (or a copy they since edited) are never touched. Old values go to
    the audit log via reset_ratings."""
    res = {}
    for dst, src in CARRY_OVER.items():
        s_r, d_r = db.get_ratings(eng, src), db.get_ratings(eng, dst)
        extra = sorted(v for v, r in d_r.items()
                       if v not in CARRY_OVER_VIDS and v in s_r and _same(s_r[v], r))
        if extra:
            db.reset_ratings(eng, extra, "system",
                             "PI 2026-12-22: reuse only the 8 agreed test items", raters=[dst])
        res[dst] = extra
    with Session(eng) as s:
        db.log(s, "system", MARK_DROP_EXTRA, res)
        s.commit()
    return res


def pi_lock_ab(eng) -> dict:
    """PI request 2026-12-29: lock Rater A and B on their behalf, only if each has rated
    every active vignette. Ratings are not touched; the audit log names the PI request."""
    active = set(db.vignettes_for_rater(eng).vid)
    res = {}
    for r in ("A", "B"):
        done = set(db.get_ratings(eng, r)) & active
        if db.is_locked(eng, r):
            res[r] = "already locked"
        elif active and done == active:
            db.set_lock(eng, r, True, "system (PI request)", PI_LOCK_REASON)
            res[r] = f"locked ({len(done)}/{len(active)})"
        else:
            res[r] = f"not locked: {len(done)}/{len(active)} rated"
    with Session(eng) as s:
        db.log(s, "system", MARK_PI_LOCK, res)
        s.commit()
    return res


def consensus9(eng) -> dict:
    """PI request 2026-12-30: enter the psychiatrists' 9 consensus votes.

    Skips an item that already has a consensus label or note, or where A and B do not
    currently disagree. Ratings and the 'in set 150' tick are not touched."""
    a, b = db.get_ratings(eng, "A"), db.get_ratings(eng, "B")
    cons = {r.vid: r for r in db.table(eng, db.Consensus).itertuples()}
    res = {}
    for vid, (label, note) in CONSENSUS9.items():
        if vid not in a or vid not in b or a[vid].label == b[vid].label:
            res[vid] = "skipped: A and B do not disagree"
        elif vid in cons and (cons[vid].label or cons[vid].note):
            res[vid] = f"skipped: already entered ({cons[vid].label or 'note only'})"
        else:
            db.save_consensus(eng, vid, "system (PI request)", label=label,
                              note=f"{_SRC} · {note}")
            res[vid] = label
    with Session(eng) as s:
        db.log(s, "system", MARK_CONSENSUS9, res)
        s.commit()
    return res


def _note_with_reason(vid: str) -> str:
    base = CONSENSUS9[vid][1].split(" · เหตุผล:")[0]
    if vid == "V-019":
        base = f"{base.split(' · insight:')[0]} · {V019_INSIGHT}"
    return f"{_SRC_FINAL} · {base} · เหตุผล: {REASONS[vid]}"


def consensus_reasons(eng) -> dict:
    """PI request 2026-12-30: put the final sheet's reasons in the 9 consensus notes and set the V-019
    insight to good/fair. Replaces only a note that consensus9 wrote; a note edited since
    then is kept. Labels and the 'in set 150' tick are not touched."""
    cons = {r.vid: r.note for r in db.table(eng, db.Consensus).itertuples()}
    res = {}
    for vid in REASONS:
        if cons.get(vid) == f"{_SRC} · {CONSENSUS9[vid][1]}":
            db.save_consensus(eng, vid, "system (PI request)", note=_note_with_reason(vid))
            res[vid] = "note updated"
        else:
            res[vid] = "skipped: note is not the one filled by consensus9"
    with Session(eng) as s:
        db.log(s, "system", MARK_REASONS, res)
        s.commit()
    return res


def select_150(eng) -> dict:
    """PI request 2026-12-30: tick the 150 test-set items. Does nothing if any item is already
    ticked, or if the final labels of the selection are not exactly 75:75. Labels, notes and
    ratings are not touched."""
    m = analysis.merged(analysis.load_all(eng))
    main = set(m[m.set_role == "หลัก"].vid) if len(m) else set()
    pick = (main - {SET150_OUT}) | {SET150_IN}
    lab = m[m.vid.isin(pick)].final_label.value_counts().to_dict() if len(m) else {}
    if len(m) and m.include.any():
        res = {"result": f"skipped: {int(m.include.sum())} items already ticked"}
    elif lab != {"BDD": TARGET_PER_CLASS, "Non-BDD": TARGET_PER_CLASS}:
        res = {"result": "skipped: selection is not 75:75", "labels": lab}
    else:
        res = {"result": "ticked 150", "out": SET150_OUT, "in": SET150_IN, "labels": lab,
               "vids": sorted(pick)}
    with Session(eng) as s:
        if res["result"] == "ticked 150":
            for vid in sorted(pick):
                c = s.get(db.Consensus, vid)
                if c is None:
                    c = db.Consensus(vid=vid, label="", note="")
                    s.add(c)
                c.include = True
                c.updated_at = db.now()
        db.log(s, "system (PI request)", MARK_SET150, res)
        s.commit()
    return res


def run(eng):
    """Called on every app start; cheap after the first call per process."""
    if id(eng) in _DONE or os.environ.get("BDD_SKIP_MIGRATIONS"):
        return eng
    if not has_run(eng, MARK_V11_CARRY8):
        v11_carry8(eng)
    if not has_run(eng, MARK_DROP_EXTRA):
        drop_extra_test_copies(eng)
    if not has_run(eng, MARK_PI_LOCK):
        pi_lock_ab(eng)
    if not has_run(eng, MARK_CONSENSUS9):
        consensus9(eng)
    if not has_run(eng, MARK_REASONS):
        consensus_reasons(eng)
    if not has_run(eng, MARK_SET150):
        select_150(eng)
    _DONE.add(id(eng))
    return eng

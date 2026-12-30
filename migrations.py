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

import db
from config import CARRY_OVER, CARRY_OVER_VIDS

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
MARK_V019_INSIGHT = "migration:v019_insight_20261230"
V019_NOTE = ("เกณฑ์ A☑ B☑ C☑ D☑ · insight: good/fair (PI แจ้งแก้จาก poor 2026-12-30) · "
             "เหตุผล: เป็น BDD")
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


def v019_insight(eng) -> dict:
    """PI correction 2026-12-30: V-019 insight is good/fair. Replaces only the note that
    consensus9 wrote; a note edited since then is kept. Label and tick are not touched."""
    filled = f"{_SRC} · {CONSENSUS9['V-019'][1]}"
    with Session(eng) as s:
        c = s.get(db.Consensus, "V-019")
        note = c.note if c else None
    if note == filled:
        db.save_consensus(eng, "V-019", "system (PI request)", note=f"{_SRC} · {V019_NOTE}")
        res = {"V-019": "note updated: insight good/fair"}
    else:
        res = {"V-019": "skipped: note is not the one filled by consensus9"}
    with Session(eng) as s:
        db.log(s, "system", MARK_V019_INSIGHT, res)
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
    if not has_run(eng, MARK_V019_INSIGHT):
        v019_insight(eng)
    _DONE.add(id(eng))
    return eng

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


def run(eng):
    """Called on every app start; cheap after the first call per process."""
    if id(eng) in _DONE or os.environ.get("BDD_SKIP_MIGRATIONS"):
        return eng
    if not has_run(eng, MARK_V11_CARRY8):
        v11_carry8(eng)
    if not has_run(eng, MARK_DROP_EXTRA):
        drop_extra_test_copies(eng)
    _DONE.add(id(eng))
    return eng

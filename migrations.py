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


def run(eng):
    """Called on every app start; cheap after the first call per process."""
    if id(eng) in _DONE or os.environ.get("BDD_SKIP_MIGRATIONS"):
        return eng
    if not has_run(eng, MARK_V11_CARRY8):
        v11_carry8(eng)
    _DONE.add(id(eng))
    return eng

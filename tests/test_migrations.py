"""One-time start-up step: load V11 and reuse the 8 agreed test ratings (T1->A, T2->B)."""
import json
import sys
from pathlib import Path

import pandas as pd
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import db  # noqa: E402
import migrations  # noqa: E402
from auth import make_hash  # noqa: E402
from config import CARRY_OVER_VIDS  # noqa: E402

TWENTY = CARRY_OVER_VIDS + ["V-022", "V-027", "V-028", "V-031", "V-061", "V-098",
                            "V-105", "V-109", "V-120", "V-125", "V-152", "V-170"]
RATE = dict(crit_a=True, crit_b=True, crit_c=True, crit_d=True, label="BDD",
            insight="poor", confidence=4, note="c")


def _live_like_db(path):
    """DB as on the live app: old (V3-like) texts, T1/T2 rated the 20 test items."""
    eng = db.get_engine(f"sqlite:///{path}")
    rows = json.loads((ROOT / "data/vignettes_V11.json").read_text(encoding="utf-8"))["rows"]
    old = pd.DataFrame(rows).assign(text=lambda d: "old " + d.text)
    db.upsert_vignettes(eng, old, "pi")
    for v in TWENTY:
        db.save_rating(eng, "T1", v, RATE, "T1")
        db.save_rating(eng, "T2", v, dict(RATE, label="Non-BDD"), "T2")
    db.save_rating(eng, "B", "V-001", dict(RATE, note="own"), "B")
    return eng, rows


def test_v11_carry8_once(tmp_path, monkeypatch):
    monkeypatch.delenv("BDD_SKIP_MIGRATIONS", raising=False)
    eng, rows = _live_like_db(tmp_path / "t.db")
    migrations.run(eng)
    vig = db.table(eng, db.Vignette).set_index("vid")
    assert len(vig) == 170
    assert all(vig.loc[r["vid"], "text"] == r["text"] for r in rows)          # V11 texts
    a, b = db.get_ratings(eng, "A"), db.get_ratings(eng, "B")
    assert sorted(a) == sorted(CARRY_OVER_VIDS) == sorted(b)
    assert b["V-001"].note == "own" and a["V-038"].label == "BDD"
    assert len(db.get_ratings(eng, "T1")) == 20                              # test data kept
    # idempotent: a new process (fresh _DONE) does not run it again
    migrations._DONE.clear()
    db.save_rating(eng, "A", "V-022", RATE, "A")
    migrations.run(eng)
    au = db.table(eng, db.Audit)
    assert (au.action == migrations.MARK_V11_CARRY8).sum() == 1
    assert len(db.get_ratings(eng, "A")) == 9


def test_v11_carry8_through_app(tmp_path, monkeypatch):
    eng, _ = _live_like_db(tmp_path / "t.db")
    monkeypatch.delenv("BDD_SKIP_MIGRATIONS", raising=False)
    migrations._DONE.clear()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.secrets["DATABASE_URL"] = f"sqlite:///{tmp_path/'t.db'}"
    at.secrets["users"] = {"pi": {"name": "PI", "role": "pi", "password_hash": make_hash("x")}}
    at.run()
    at.text_input[0].input("pi")
    at.text_input[1].input("x")
    at.button[0].click()
    at = at.run()
    assert not at.exception
    vals = [m.value for m in at.metric]
    assert "8 / 170" in vals and vals.count("8 / 170") >= 2


def test_drop_extra_12(tmp_path, monkeypatch):
    """Live case: all 20 had been copied by hand before the 8-item rule -> 20/170."""
    monkeypatch.delenv("BDD_SKIP_MIGRATIONS", raising=False)
    migrations._DONE.clear()
    eng, _ = _live_like_db(tmp_path / "t.db")
    db.copy_test_ratings(eng, "T1", "A", TWENTY, "pi")
    db.copy_test_ratings(eng, "T2", "B", TWENTY, "pi")
    db.save_rating(eng, "A", "V-022", dict(RATE, note="แก้เอง"), "A")      # edited copy: keep
    db.save_rating(eng, "A", "V-030", RATE, "A")                          # own answer: keep
    with Session(eng) as s:                                               # V11 step already ran
        db.log(s, "system", migrations.MARK_V11_CARRY8, {})
        s.commit()
    migrations.run(eng)
    a, b = db.get_ratings(eng, "A"), db.get_ratings(eng, "B")
    assert sorted(b) == sorted(CARRY_OVER_VIDS)                            # B: V-001 own + 7
    assert b["V-001"].note == "own"
    assert sorted(a) == sorted(CARRY_OVER_VIDS + ["V-022", "V-030"])
    assert len(db.get_ratings(eng, "T1")) == 20
    migrations._DONE.clear()
    migrations.run(eng)
    au = db.table(eng, db.Audit)
    assert (au.action == migrations.MARK_DROP_EXTRA).sum() == 1


def test_pi_lock_ab(tmp_path, monkeypatch):
    monkeypatch.delenv("BDD_SKIP_MIGRATIONS", raising=False)
    migrations._DONE.clear()
    eng, _ = _live_like_db(tmp_path / "t.db")
    with Session(eng) as s:                       # earlier one-time steps already ran
        db.log(s, "system", migrations.MARK_V11_CARRY8, {})
        db.log(s, "system", migrations.MARK_DROP_EXTRA, {})
        s.commit()
    vids = db.vignettes_for_rater(eng).vid.tolist()
    for v in vids:
        db.save_rating(eng, "A", v, RATE, "A")
    for v in vids[:-1]:
        db.save_rating(eng, "B", v, RATE, "B")       # B misses one -> stays open
    before = db.table(eng, db.Rating).drop(columns=[]).sort_values(["rater", "vid"])
    migrations.run(eng)
    assert db.is_locked(eng, "A") and not db.is_locked(eng, "B")
    after = db.table(eng, db.Rating).sort_values(["rater", "vid"])
    assert before.reset_index(drop=True).equals(after.reset_index(drop=True))   # no rating changed
    au = db.table(eng, db.Audit)
    lk = au[au.action == "lock"]
    assert len(lk) == 1 and lk.iloc[0].user == "system (PI request)"
    assert "PI (MaxM)" in lk.iloc[0].detail
    migrations._DONE.clear()
    migrations.run(eng)
    assert (db.table(eng, db.Audit).action == migrations.MARK_PI_LOCK).sum() == 1


def test_consensus9(tmp_path, monkeypatch):
    monkeypatch.delenv("BDD_SKIP_MIGRATIONS", raising=False)
    migrations._DONE.clear()
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    rows = json.loads((ROOT / "data/vignettes_V11.json").read_text(encoding="utf-8"))["rows"]
    db.upsert_vignettes(eng, pd.DataFrame(rows), "pi")
    with Session(eng) as s:                       # earlier one-time steps already ran
        for mark in (migrations.MARK_V11_CARRY8, migrations.MARK_DROP_EXTRA,
                     migrations.MARK_PI_LOCK):
            db.log(s, "system", mark, {})
        s.commit()
    votes = migrations.CONSENSUS9
    for v in votes:
        db.save_rating(eng, "A", v, dict(RATE, label="Non-BDD"), "A")
        db.save_rating(eng, "B", v, RATE, "B")
    db.save_rating(eng, "A", "V-170", RATE, "A")                      # now agree -> skip
    db.save_consensus(eng, "V-149", "pi", label="Non-BDD", note="PI")  # own entry -> keep
    db.save_consensus(eng, "V-080", "pi", include=True)               # tick only -> fill, keep tick
    migrations.run(eng)
    c = db.table(eng, db.Consensus).set_index("vid")
    assert "V-170" not in c.index
    assert (c.at["V-149", "label"], c.at["V-149", "note"]) == ("Non-BDD", "PI")
    assert c.at["V-019", "label"] == "BDD" and "insight: good/fair" in c.at["V-019", "note"]
    for v in set(votes) - {"V-019", "V-149", "V-170"}:
        assert c.at[v, "label"] == votes[v][0] and migrations.REASONS[v] in c.at[v, "note"]
    assert c.include.to_dict() == {v: v == "V-080" for v in c.index}
    import analysis
    fin = analysis.merged(analysis.load_all(eng)).set_index("vid").final_label
    assert fin["V-048"] == "Non-BDD" and fin["V-019"] == "BDD"
    # runs once: a later PI edit is not overwritten
    db.save_consensus(eng, "V-019", "pi", label="BDD", note="แก้ insight")
    migrations._DONE.clear()
    migrations.run(eng)
    assert db.table(eng, db.Consensus).set_index("vid").at["V-019", "note"] == "แก้ insight"


def test_consensus_reasons(tmp_path):
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    for v, (label, note) in migrations.CONSENSUS9.items():
        db.save_consensus(eng, v, "pi", label=label, note=f"{migrations._SRC} · {note}",
                          include=v == "V-080")
    db.save_consensus(eng, "V-109", "pi", note="แก้เอง")               # edited by hand -> keep
    before = db.table(eng, db.Consensus).set_index("vid")
    migrations.consensus_reasons(eng)
    c = db.table(eng, db.Consensus).set_index("vid")
    assert c.label.equals(before.label) and c.include.equals(before.include)
    assert c.at["V-109", "note"] == "แก้เอง"
    for v in set(migrations.REASONS) - {"V-109"}:
        assert c.at[v, "note"].endswith(migrations.REASONS[v])
        assert c.at[v, "note"].count("เหตุผล:") == 1
    assert "A☑ B☑ C☑ D☐" in c.at["V-048", "note"] and "A☐ B☐ C☐ D☐" in c.at["V-057", "note"]
    assert "insight: good/fair" in c.at["V-019", "note"] and "รอยืนยัน" not in c.at["V-019", "note"]
    assert "insight: absent/delusional" in c.at["V-080", "note"]


def _live_after_consensus(path):
    """All 170 rated and agreeing with the blueprint, except the 9 settled by consensus."""
    eng = db.get_engine(f"sqlite:///{path}")
    rows = json.loads((ROOT / "data/vignettes_V11.json").read_text(encoding="utf-8"))["rows"]
    db.upsert_vignettes(eng, pd.DataFrame(rows), "pi")
    with Session(eng) as s:
        for r in rows:
            lab = "BDD" if r["cls"] == "BDD-positive" else "Non-BDD"
            split = r["vid"] in migrations.CONSENSUS9
            for who in ("A", "B"):
                x = "ข้อมูลไม่พอ" if split and who == "A" else lab
                s.add(db.Rating(rater=who, vid=r["vid"], **dict(RATE, label=x)))
        s.commit()
    migrations.consensus9(eng)
    return eng


def test_select_150(tmp_path):
    import analysis
    eng = _live_after_consensus(tmp_path / "a.db")
    before = db.table(eng, db.Consensus).set_index("vid")
    assert migrations.select_150(eng)["result"] == "ticked 150"
    m = analysis.merged(analysis.load_all(eng)).set_index("vid")
    inc = m[m.include]
    assert inc.final_label.value_counts().to_dict() == {"BDD": 75, "Non-BDD": 75}
    assert m.at["V-046", "include"] and not m.at["V-057", "include"]
    assert m.at["V-046", "stratum_code"] == m.at["V-057", "stratum_code"]
    assert (inc.set_role != "หลัก").sum() == 1
    after = db.table(eng, db.Consensus).set_index("vid").loc[before.index]
    assert after.label.equals(before.label) and after.note.equals(before.note)
    assert "skipped" in migrations.select_150(eng)["result"]              # existing ticks are kept

    eng = _live_after_consensus(tmp_path / "b.db")
    db.save_consensus(eng, "V-019", "pi", label="")                       # still unsettled -> skip
    assert "not 75:75" in migrations.select_150(eng)["result"]
    assert not db.table(eng, db.Consensus).include.any()

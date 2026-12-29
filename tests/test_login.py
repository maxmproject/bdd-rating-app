"""Login path tests using Streamlit's AppTest (no browser)."""
import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from auth import hash_problem, make_hash, verify  # noqa: E402

H = make_hash("secret1")


def test_verify_tolerates_whitespace():
    assert verify("secret1", "  " + H + "\n")
    assert not verify("wrong", H)
    assert hash_problem(H) == "" and hash_problem(" " + H) == ""
    assert hash_problem("pbkdf2_sha256$200000$abc") != ""
    assert hash_problem("") != ""


def _app(tmp_path, users):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
    at.secrets["DATABASE_URL"] = f"  sqlite:///{tmp_path/'t.db'}  "
    at.secrets["users"] = users
    return at.run()


def _login(at, u, p):
    at.text_input[0].input(u)
    at.text_input[1].input(p)
    at.button[0].click()
    return at.run()


@pytest.fixture
def users():
    return {"Witkanit": {"name": "PI", "role": "pi", "password_hash": " " + H + " "},
            "klampu": {"name": "A", "role": "rater", "rater": "A", "password_hash": H}}


def test_login_case_and_space_insensitive(tmp_path, users):
    at = _login(_app(tmp_path, users), "  witKANIT ", "secret1")
    assert not at.exception
    assert at.session_state["user"]["role"] == "pi"


def test_login_messages(tmp_path, users):
    at = _login(_app(tmp_path, users), "nobody", "secret1")
    assert "ไม่พบ username" in at.error[0].value
    at = _login(_app(tmp_path, users), "klampu", "bad")
    assert at.error[0].value == "Password ไม่ถูกต้อง"
    bad = dict(users, klampu=dict(users["klampu"], password_hash="pbkdf2_sha256$x"))
    at = _login(_app(tmp_path, bad), "klampu", "secret1")
    assert "รูปแบบไม่ถูกต้อง" in at.error[0].value


def test_rater_login_reaches_form(tmp_path, users):
    at = _login(_app(tmp_path, users), "klampu", "secret1")
    assert not at.exception
    assert at.session_state["user"]["rater"] == "A"


def test_test_account_sees_shared_20(tmp_path):
    import db
    from config import TEST_AREAS
    areas = [a for v in TEST_AREAS.values() for a in v]
    rows = [(f"V-{i:03d}", "x", "หลัก", c, "", a) for i, (a, c) in enumerate(
        ((a, c) for a in areas for c in ("BDD-positive", "BDD-negative") for _ in range(4)), 1)]
    import pandas as pd
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    users = {"test1": {"name": "t", "role": "rater", "rater": "T1", "password_hash": H}}
    at = _login(_app(tmp_path, users), "test1", "secret1")
    assert not at.exception
    assert at.sidebar.metric[0].value == "0 / 20"


def test_pi_page_renders_with_test_sets(tmp_path):
    import pandas as pd
    import db
    from config import TEST_AREAS
    areas = [a for v in TEST_AREAS.values() for a in v]
    rows = [(f"V-{i:03d}", "x", "หลัก", c, "", a) for i, (a, c) in enumerate(
        ((a, c) for a in areas for c in ("BDD-positive", "BDD-negative") for _ in range(4)), 1)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    users = {"pi": {"name": "PI", "role": "pi", "password_hash": H}}
    at = _login(_app(tmp_path, users), "pi", "secret1")
    assert not at.exception
    labels = [b.label for b in at.button]
    assert "สร้างไฟล์ Excel ของบัญชีทดสอบ" in labels
    btn = [b for b in at.button if b.label == "สร้างไฟล์ Excel ของบัญชีทดสอบ"][0]
    at = btn.click().run()
    assert not at.exception


def test_stale_module_reference_is_refreshed(tmp_path, users):
    """After a redeploy an unchanged module (rater_view) must not keep the old db module."""
    import sys
    at = _app(tmp_path, users)
    assert not at.exception
    # what Streamlit does on redeploy: drops the changed module (db) only
    old_db = sys.modules.pop("db")
    assert sys.modules["rater_view"].db is old_db             # stale reference
    sys._bdd_rating_sig = ("pretend", "files changed")
    at = _app(tmp_path, users)
    assert not at.exception
    assert sys.modules["db"] is not old_db
    assert sys.modules["rater_view"].db is sys.modules["db"]   # refreshed
    assert sys.modules["pi_view"].db is sys.modules["db"]


def _seed_vignettes(tmp_path):
    import pandas as pd
    import db
    from config import TEST_AREAS
    areas = [a for v in TEST_AREAS.values() for a in v]
    rows = [(f"V-{i:03d}", "x", "หลัก", c, "", a) for i, (a, c) in enumerate(
        ((a, c) for a in areas for c in ("BDD-positive", "BDD-negative") for _ in range(4)), 1)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    return eng


def test_locked_test_account_reopens_when_set_grows(tmp_path):
    """V1.2 -> V1.3: test1 had locked after 10; the shared set is now 20 -> must be able to submit."""
    import db
    from test_sets import default_sets
    eng = _seed_vignettes(tmp_path)
    old = default_sets(db.test_pool(eng))
    for r, vids in old.items():
        db.set_assignment(eng, r, vids, "old")
    rate = dict(crit_a=False, crit_b=False, crit_c=False, crit_d=True, label="Non-BDD",
                insight="", confidence=3, note="")
    for v in old["T1"]:
        db.save_rating(eng, "T1", v, rate, "T1")
    db.set_lock(eng, "T1", True, "T1")
    db.set_lock(eng, "A", True, "A")
    users = {"test1": {"name": "t", "role": "rater", "rater": "T1", "password_hash": H}}
    at = _login(_app(tmp_path, users), "test1", "secret1")
    assert not at.exception
    assert at.sidebar.metric[0].value == "10 / 20"
    assert not db.is_locked(eng, "T1")
    assert any(b.label.startswith("บันทึก") for b in at.button)       # submit button is back
    assert db.is_locked(eng, "A")                                       # real rater untouched


def test_test5_and_pi_test_agreement(tmp_path):
    import db
    import pandas as pd
    from config import TEST_AREAS
    areas = [a for v in TEST_AREAS.values() for a in v]
    rows = [(f"V-{i:03d}", "x", "หลัก", c, "", a) for i, (a, c) in enumerate(
        ((a, c) for a in areas for c in ("BDD-positive", "BDD-negative") for _ in range(4)), 1)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    shared = db.ensure_test_assignment(eng)
    rate = dict(crit_a=True, crit_b=True, crit_c=True, crit_d=True, label="BDD",
                insight="poor", confidence=4, note="c")
    for vid in shared[:4]:
        db.save_rating(eng, "T3", vid, rate, "T3")
        db.save_rating(eng, "T5", vid, rate, "T5")
    users = {"test5": {"name": "t5", "role": "rater", "rater": "T5", "password_hash": H},
             "pi": {"name": "PI", "role": "pi", "password_hash": H}}
    at = _login(_app(tmp_path, users), "test5", "secret1")
    assert not at.exception
    assert at.sidebar.metric[0].value == "4 / 20"
    at = _login(_app(tmp_path, users), "pi", "secret1")
    assert not at.exception
    radio = next(r for r in at.radio if r.label == "ชุดข้อมูล")
    at = radio.set_value(radio.options[1]).run()
    at.selectbox(key="agr_t1").set_value("T3").run()
    at = at.selectbox(key="agr_t2").set_value("T5").run()
    assert not at.exception
    assert any("ยังประเมินไม่ครบ" in w.value for w in at.warning)


def test_pi_carry_over_ui(tmp_path):
    import db
    import pandas as pd
    from config import TEST_AREAS
    areas = [a for v in TEST_AREAS.values() for a in v]
    rows = [(f"V-{i:03d}", "x", "หลัก", c, "", a) for i, (a, c) in enumerate(
        ((a, c) for a in areas for c in ("BDD-positive", "BDD-negative") for _ in range(4)), 1)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    shared = db.ensure_test_assignment(eng)
    rate = dict(crit_a=True, crit_b=True, crit_c=True, crit_d=True, label="BDD",
                insight="poor", confidence=4, note="c")
    for vid in shared[:3]:
        db.save_rating(eng, "T1", vid, rate, "T1")
    users = {"pi": {"name": "PI", "role": "pi", "password_hash": H}}
    at = _login(_app(tmp_path, users), "pi", "secret1")
    at = at.multiselect(key="carry_pick_A").set_value(shared[:3]).run()
    btn = next(b for b in at.button if b.key == "carry_btn_A")
    at = btn.click().run()
    assert not at.exception
    assert len(db.get_ratings(eng, "A")) == 3


def test_pi_carry_fixed_8(tmp_path):
    import db
    import pandas as pd
    from config import CARRY_OVER_VIDS
    ids = [f"V-{i:03d}" for i in range(1, 171)]
    rows = [(v, "x", "หลัก", "BDD-positive" if i % 2 else "BDD-negative", "", "จมูก")
            for i, v in enumerate(ids)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    twenty = CARRY_OVER_VIDS + ["V-022", "V-027", "V-028", "V-031", "V-061", "V-098",
                                "V-105", "V-109", "V-120", "V-125", "V-152", "V-170"]
    rate = dict(crit_a=True, crit_b=True, crit_c=True, crit_d=True, label="BDD",
                insight="poor", confidence=4, note="c")
    for v in twenty:
        db.save_rating(eng, "T1", v, rate, "T1")
        db.save_rating(eng, "T2", v, dict(rate, label="Non-BDD"), "T2")
    db.save_rating(eng, "B", "V-001", dict(rate, note="own"), "B")     # B's own answer stays
    users = {"pi": {"name": "PI", "role": "pi", "password_hash": H}}
    at = _login(_app(tmp_path, users), "pi", "secret1")
    at = next(b for b in at.button if b.key == "carry_fixed").click().run()
    assert not at.exception
    a, b = db.get_ratings(eng, "A"), db.get_ratings(eng, "B")
    assert sorted(a) == sorted(CARRY_OVER_VIDS) and sorted(b) == sorted(CARRY_OVER_VIDS)
    assert b["V-001"].note == "own" and b["V-038"].label == "Non-BDD"
    # later V11 import changing V-001 text: flagged, but not preselected for reset
    rows[0] = ("V-001", "ข้อความใหม่", *rows[0][2:])
    res = db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                               "stratum_code", "area"]), "pi")
    assert "V-001" in res["changed_rated"] and len(db.get_ratings(eng, "A")) == 8


def test_pi_lock_button(tmp_path):
    import db
    import pandas as pd
    rows = [(f"V-{i:03d}", "x", "หลัก", "BDD-positive", "", "จมูก") for i in range(1, 4)]
    eng = db.get_engine(f"sqlite:///{tmp_path/'t.db'}")
    db.upsert_vignettes(eng, pd.DataFrame(rows, columns=["vid", "text", "set_role", "cls",
                                                         "stratum_code", "area"]), "pi")
    rate = dict(crit_a=True, crit_b=True, crit_c=True, crit_d=True, label="BDD",
                insight="poor", confidence=4, note="")
    for v in ("V-001", "V-002", "V-003"):
        db.save_rating(eng, "A", v, rate, "A")
    users = {"pi": {"name": "PI", "role": "pi", "password_hash": H}}
    at = _login(_app(tmp_path, users), "pi", "secret1")
    assert not any(b.key == "pi_lock_B" for b in at.button)          # B not complete
    at = next(b for b in at.button if b.key == "pi_lock_A").click().run()
    assert not at.exception and db.is_locked(eng, "A")

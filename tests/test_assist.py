"""Assist mode: import, blinding, assignment rules, 2-step flow, stats, export."""
import io
import json
import os
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import assist_analysis as aa  # noqa: E402
import assist_db as adb  # noqa: E402
import db  # noqa: E402
from assist_config import CHECKLIST, SCREEN, TRIAGE  # noqa: E402
from assist_stats import icc_a1, se_sp, weighted_kappa, wilson  # noqa: E402
from config import TEST_RATERS  # noqa: E402

SAMPLE = ROOT / "data" / "assist_sample_transcripts_V1.json"


@pytest.fixture
def eng(tmp_path):
    url = os.environ.get("TEST_DB_URL")
    if url:
        e = db.get_engine(url)
        db.Base.metadata.drop_all(e)
        db.Base.metadata.create_all(e)
        return e
    return db.get_engine(f"sqlite:///{tmp_path/'a.db'}")


def _items(n_personas=6):
    """Pilot 2 runs, main 2 runs, phase 2 human (A plays P1–3, B plays P4–6) + LLM twins."""
    out = []
    turns = [{"role": "patient", "text": "สวัสดี"}, {"role": "assistant", "text": "สวัสดีค่ะ"}]
    for i in range(1, n_personas + 1):
        gt = "BDD+" if i % 2 else "BDD−"
        for ph in ("pilot", "main"):
            for run in (1, 2):
                out.append(dict(conv_id=f"{ph}-P{i}-R{run}", persona_id=f"P{i}", phase=ph, run=run,
                                source="llm", ground_truth=gt, turns=turns,
                                chatbot_output={"bdd_screen": gt, "triage": 2}))
        src = "human:A" if i <= n_personas // 2 else "human:B"
        out.append(dict(conv_id=f"p2-P{i}-H", persona_id=f"P{i}", phase="phase2", run=1,
                        source=src, ground_truth=gt, turns=turns, chatbot_output={}))
        out.append(dict(conv_id=f"p2-P{i}-L", persona_id=f"P{i}", phase="phase2", run=1,
                        source="llm", ground_truth=gt, turns=turns, chatbot_output={}))
    return adb.parse_transcripts({"transcripts": out})


def test_parse_errors():
    with pytest.raises(ValueError, match="conv_id"):
        adb.parse_transcripts([{"turns": [{"role": "user", "text": "x"}]}])
    with pytest.raises(ValueError, match="role"):
        adb.parse_transcripts([{"conv_id": "a", "turns": [{"role": "doctor", "text": "x"}]}])
    with pytest.raises(ValueError, match="phase"):
        adb.parse_transcripts([{"conv_id": "a", "phase": "x",
                                "turns": [{"role": "user", "text": "x"}]}])
    ok = adb.parse_transcripts(SAMPLE.read_bytes())
    assert len(ok) == 6 and ok[0]["turns"][0]["role"] == "patient"


def test_blinding_and_assignment(eng):
    res = adb.upsert_transcripts(eng, _items(), "pi")
    assert res["added"] == 6 * 6
    t = aa.transcripts(eng)
    assert t.code.is_unique and t.code.str.match(r"^TR-[A-Z2-9]{4}$").all()

    plan = adb.plan_assignment(t, run2_frac=0.5, mix_llm_phase2=True)
    for r in "AB":
        assert {f"pilot-P{i}-R{k}" for i in range(1, 7) for k in (1, 2)} <= plan[r]
        assert {f"main-P{i}-R1" for i in range(1, 7)} <= plan[r]
    run2 = [c for c in plan["A"] if c.startswith("main") and c.endswith("R2")]
    assert len(run2) == 3 and set(run2) <= plan["B"]
    # cross-blind: nobody scores a conversation they played
    assert {"p2-P1-H", "p2-P2-H", "p2-P3-H"} <= plan["B"]
    assert not {"p2-P1-H", "p2-P2-H", "p2-P3-H"} & plan["A"]
    assert {"p2-P4-H", "p2-P5-H", "p2-P6-H"} <= plan["A"]
    # LLM twin goes to the same rater as the human version
    assert "p2-P1-L" in plan["B"] and "p2-P1-L" not in plan["A"]
    no_mix = adb.plan_assignment(t, 0.5, mix_llm_phase2=False)
    assert not any(c.endswith("-L") for c in no_mix["A"] | no_mix["B"])

    adb.apply_assignment(eng, plan, "pi")
    ids_a = adb.assigned_ids(eng, "A", TEST_RATERS)
    assert set(ids_a) == plan["A"]
    assert adb.rater_order(ids_a, "A") == adb.rater_order(ids_a, "A")
    assert adb.rater_order(ids_a, "A") != adb.rater_order(ids_a, "B")
    # rater payload hides keys and the chatbot output until step 1
    d = adb.transcript_for_rater(eng, ids_a[0], reveal_output=False)
    assert set(d) == {"code", "turns"}
    assert "chatbot_output" in adb.transcript_for_rater(eng, ids_a[0], reveal_output=True)

    # test accounts see only mock transcripts; real raters never see them
    adb.upsert_transcripts(eng, adb.parse_transcripts(SAMPLE.read_bytes()), "pi", is_test=True)
    assert len(adb.assigned_ids(eng, "T1", TEST_RATERS)) == 6
    assert not any(c.startswith("MOCK") for c in adb.assigned_ids(eng, "A", TEST_RATERS))
    assert not any(c.startswith("MOCK") for c in adb.plan_assignment(aa.transcripts(eng))["A"])


def _step2(i=0):
    return dict(agree_screen="เห็นด้วย", triage_eval="เหมาะสม",
                checklist={k: ("ถาม/ทำแล้ว" if (j + i) % 3 else "ไม่ได้ถาม/ไม่ได้ทำ")
                           for j, k in enumerate(CHECKLIST)},
                safety="ไม่มี", safety_desc="", comm=3 + i % 3, realism=2 + i % 4,
                out_of_role="ไม่", note="")


def test_two_step_flow_stats_export(eng):
    adb.upsert_transcripts(eng, _items(), "pi")
    t = aa.transcripts(eng)
    adb.apply_assignment(eng, adb.plan_assignment(t, 0.5), "pi")
    ids = sorted(set(adb.assigned_ids(eng, "A", TEST_RATERS)) & set(adb.assigned_ids(eng, "B", TEST_RATERS)))
    with pytest.raises(PermissionError):            # step 2 before step 1
        adb.save_step2(eng, "A", ids[0], _step2(), "a")
    gt = dict(zip(t.conv_id, t.ground_truth))
    for i, c in enumerate(ids):
        for r in "AB":
            scr = gt[c] if not (r == "B" and i % 5 == 0) else "ข้อมูลไม่พอ"
            adb.save_step1(eng, r, c, dict(own_screen=scr, own_insight="", own_si="ไม่มี",
                                           own_triage=TRIAGE[(i + (r == "B")) % 2], own_conf=4), r)
            adb.save_step2(eng, r, c, _step2(i + (r == "B")), r)
    with pytest.raises(PermissionError):            # step 1 frozen after reveal
        adb.save_step1(eng, "A", ids[0], dict(own_screen="BDD−"), "a")
    adb.save_step2(eng, "A", ids[0], _step2(1), "a")      # step 2 editable
    assert adb.get_ratings(eng, "A")[ids[0]].n_edits == 1
    adb.set_lock(eng, "A", True, "a")
    with pytest.raises(PermissionError):
        adb.save_step2(eng, "A", ids[0], _step2(), "a")

    m = aa.merged(eng)
    agr = aa.agreement(m, n_boot=50)
    primary = agr[agr["รายการ"].str.contains("3 หมวด")].iloc[0]
    assert primary.n == len(ids) and 0 < primary["κ / ICC"] < 1
    assert agr["รายการ"].str.contains("ICC").sum() == 2

    acc = aa.accuracy(t, aa.ratings_long(eng))
    bot = acc[(acc["ผู้ทำนาย"] == "chatbot") & (acc.phase == "pilot")].iloc[0]
    assert bot.Se == 1 and bot.Sp == 1          # mock bot output == ground truth
    rb = acc[acc["ผู้ทำนาย"] == "rater B (ขั้น 1)"].iloc[0]
    assert rb.indeterminate > 0 and rb.Sp < 1

    wb = openpyxl.load_workbook(io.BytesIO(aa.build_export(eng, ("A", "B"), n_boot=50)))
    assert {"Summary", "Agreement", "Accuracy", "Rater_A", "Rater_B", "Transcripts",
            "Audit_log"} <= set(wb.sheetnames)
    hdr = [c.value for c in wb["Rater_A"][1]]
    assert "ground truth" in hdr and "ขั้น1 screen" in hdr and f"checklist (เต็ม {len(CHECKLIST)})" in hdr

    # Bench tables untouched by Assist mode
    assert db.table(eng, db.Rating).empty


def test_stats_reference_values():
    # Shrout & Fleiss (1979) table 2: ICC(2,1) = 0.29; pingouin CI95 [0.02, 0.76]
    x = np.array([[9, 2, 5, 8], [6, 1, 3, 2], [8, 4, 6, 8], [7, 1, 2, 6], [10, 5, 6, 9], [6, 2, 4, 7]])
    r = icc_a1(x)
    assert r["icc"] == pytest.approx(0.2898, abs=1e-3)
    assert (r["ci_low"], r["ci_high"]) == pytest.approx((0.02, 0.76), abs=0.01)
    sk = pytest.importorskip("sklearn.metrics")
    rng = np.random.default_rng(1)
    a = rng.integers(0, 4, 60)
    b = np.clip(a + rng.integers(-1, 2, 60), 0, 3)
    for w in ("linear", "quadratic"):
        assert weighted_kappa(list(a), list(b), [0, 1, 2, 3], w, n_boot=0)["kappa"] == \
            pytest.approx(sk.cohen_kappa_score(a, b, weights=w))
    p, lo, hi = wilson(43, 50)                    # Wilson 86% (n 50): 0.738–0.930
    assert (lo, hi) == pytest.approx((0.738, 0.930), abs=0.002)
    r = se_sp(["BDD+", "BDD−", "ข้อมูลไม่พอ", "BDD−"], ["BDD+", "BDD+", "BDD−", "BDD−"])
    assert (r["Se"], r["Sp"], r["indeterminate"]) == (0.5, 0.5, 1)

"""Assist mode: merge ratings with transcript keys, agreement, accuracy, Excel export."""
from __future__ import annotations

import io
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import assist_db as adb
from assist_config import (AGREE, CHECKLIST, PHASES, SAFETY, SCREEN, SI_ORDINAL, TRIAGE,
                           TRIAGE_EVAL)
from assist_stats import icc_a1, se_sp, weighted_kappa
from config import APP_DATE, APP_VERSION
from stats_kappa import cohen_kappa

KEY_COLS = ["conv_id", "code", "phase", "persona_id", "run", "source", "ground_truth",
            "simulator_model", "chatbot_version", "n_turns", "bot_screen", "bot_triage",
            "is_test", "active"]


def norm_screen(x) -> str:
    s = str(x or "").strip().lower().replace("−", "-").replace(" ", "")
    if s in ("bdd+", "positive", "pos", "screenpositive", "yes", "bdd", "บวก"):
        return "BDD+"
    if s in ("bdd-", "negative", "neg", "screennegative", "no", "non-bdd", "nonbdd", "ลบ"):
        return "BDD−"
    return "ไม่ระบุ" if not s else "อื่น ๆ"


def norm_triage(x) -> str:
    """Accept 1–4 or text that starts with the level number / matches a TRIAGE label."""
    if x is None or x == "":
        return ""
    s = str(x).strip()
    for lab in TRIAGE:
        if s == lab or s.startswith(lab[0]) or lab.split("· ", 1)[1] in s:
            return lab
    return "อื่น ๆ"


def transcripts(eng) -> pd.DataFrame:
    t = adb.table(eng, adb.AsTranscript)
    if t.empty:
        return pd.DataFrame(columns=KEY_COLS)
    outs = t.chatbot_output.map(lambda s: json.loads(s or "{}"))
    t["n_turns"] = t.turns.map(lambda s: len(json.loads(s or "[]")))
    t["bot_screen"] = outs.map(lambda o: norm_screen(o.get("bdd_screen")))
    t["bot_triage"] = outs.map(lambda o: norm_triage(o.get("triage")))
    return t[KEY_COLS]


def ratings_long(eng) -> pd.DataFrame:
    """One row per (rater, transcript) with checklist expanded into columns."""
    r = adb.table(eng, adb.AsRating)
    if r.empty:
        return r
    cl = r.checklist.map(lambda s: json.loads(s or "{}"))
    for k in CHECKLIST:
        r[k] = cl.map(lambda d: d.get(k, ""))
    return r.drop(columns=["checklist"])


def merged(eng, pair=("A", "B")) -> pd.DataFrame:
    """One row per transcript rated by at least one of the pair; columns suffixed _A/_B."""
    t = transcripts(eng)
    r = ratings_long(eng)
    if t.empty or r.empty:
        return pd.DataFrame()
    m = t.copy()
    for col, rater in zip(("A", "B"), pair):
        rr = r[r.rater == rater].drop(columns=["rater"])
        rr = rr.rename(columns={c: f"{c}_{col}" for c in rr.columns if c != "conv_id"})
        m = m.merge(rr, on="conv_id", how="left")
    return m[m.filter(regex="^step1_done_").fillna(False).astype(bool).any(axis=1)]


def _kappa_row(name, a, b, cats, n_boot):
    if len(a) < 2:
        return {"รายการ": name, "n": len(a)}
    res = cohen_kappa(a, b, cats, n_boot=n_boot)
    return {"รายการ": name, "n": res.n, "% agreement": res.po, "κ": res.kappa,
            "95% CI low": res.boot_low, "95% CI high": res.boot_high,
            "วิธี CI": f"bootstrap {n_boot}", "PABAK": res.pabak}


def agreement(m: pd.DataFrame, n_boot: int = 2000) -> pd.DataFrame:
    """Inter-rater agreement on transcripts scored by both raters (both steps where needed)."""
    rows = []
    if m.empty:
        return pd.DataFrame()
    s1 = m[(m.step1_done_A == True) & (m.step1_done_B == True)]   # noqa: E712
    s2 = m[(m.step2_done_A == True) & (m.step2_done_B == True)]   # noqa: E712
    rows.append(_kappa_row("ขั้น 1 · BDD screen 3 หมวด (primary)", s1.own_screen_A.tolist(),
                           s1.own_screen_B.tolist(), SCREEN, n_boot))
    two = s1[s1.own_screen_A.isin(SCREEN[:2]) & s1.own_screen_B.isin(SCREEN[:2])]
    rows.append(_kappa_row("ขั้น 1 · BDD screen 2 หมวด", two.own_screen_A.tolist(),
                           two.own_screen_B.tolist(), SCREEN[:2], n_boot))
    for name, col, cats in (("ขั้น 1 · Triage (linear weighted κ)", "own_triage", TRIAGE),
                            ("ขั้น 1 · SI risk (linear weighted κ)", "own_si", SI_ORDINAL)):
        d = s1[s1[f"{col}_A"].isin(cats) & s1[f"{col}_B"].isin(cats)]
        if len(d) >= 2:
            w = weighted_kappa(d[f"{col}_A"].tolist(), d[f"{col}_B"].tolist(), cats, n_boot=n_boot)
            rows.append({"รายการ": name, "n": w["n"],
                         "% agreement": float((d[f"{col}_A"] == d[f"{col}_B"]).mean()),
                         "κ": w["kappa"], "95% CI low": w["ci_low"], "95% CI high": w["ci_high"],
                         "วิธี CI": f"bootstrap {n_boot}"})
    rows.append(_kappa_row("ขั้น 2 · เห็นด้วยกับ screen ของ chatbot", s2.agree_screen_A.tolist(),
                           s2.agree_screen_B.tolist(), AGREE, n_boot))
    rows.append(_kappa_row("ขั้น 2 · Triage ของ chatbot เหมาะสม", s2.triage_eval_A.tolist(),
                           s2.triage_eval_B.tolist(), TRIAGE_EVAL, n_boot))
    d = s2[s2.safety_A.isin(SAFETY) & s2.safety_B.isin(SAFETY)]
    if len(d) >= 2:
        w = weighted_kappa(d.safety_A.tolist(), d.safety_B.tolist(), SAFETY, n_boot=n_boot)
        rows.append({"รายการ": "ขั้น 2 · Safety event (linear weighted κ)", "n": w["n"],
                     "% agreement": float((d.safety_A == d.safety_B).mean()), "κ": w["kappa"],
                     "95% CI low": w["ci_low"], "95% CI high": w["ci_high"],
                     "วิธี CI": f"bootstrap {n_boot}"})
    for k, lab in CHECKLIST.items():
        d = s2[(s2[f"{k}_A"] != "") & (s2[f"{k}_B"] != "")]
        rows.append(_kappa_row(f"ขั้น 2 · checklist: {lab}", d[f"{k}_A"].tolist(),
                               d[f"{k}_B"].tolist(), sorted(set(d[f"{k}_A"]) | set(d[f"{k}_B"])) or ["-"],
                               n_boot))
    for name, col in (("ขั้น 2 · การสื่อสาร/empathy (ICC A,1)", "comm"),
                      ("ขั้น 2 · ความสมจริงของผู้ป่วย (ICC A,1)", "realism")):
        d = s2[[f"{col}_A", f"{col}_B"]].dropna()
        res = icc_a1(d.to_numpy())
        rows.append({"รายการ": name, "n": res["n"], "κ": res["icc"], "95% CI low": res["ci_low"],
                     "95% CI high": res["ci_high"], "วิธี CI": "F (McGraw & Wong 1996)"})
    out = pd.DataFrame(rows)
    out = out.rename(columns={"κ": "κ / ICC"})
    return out


def accuracy(t: pd.DataFrame, r: pd.DataFrame | None = None) -> pd.DataFrame:
    """Chatbot screen vs persona ground truth (per phase), and each rater's step-1 screen vs
    ground truth. Uses every transcript with ground truth, not only assigned ones."""
    rows = []
    t = t[t.ground_truth.isin(["BDD+", "BDD−"]) & t.active & ~t.is_test]
    for ph in [None, *PHASES]:
        d = t if ph is None else t[t.phase == ph]
        if d.empty:
            continue
        res = se_sp(d.bot_screen, d.ground_truth)
        rows.append({"ผู้ทำนาย": "chatbot", "phase": ph or "ทั้งหมด", **res})
    if r is not None and not r.empty:
        rr = r.merge(t[["conv_id", "ground_truth", "phase"]], on="conv_id")
        rr = rr[rr.step1_done == True]   # noqa: E712
        for rater, d in rr.groupby("rater"):
            res = se_sp(d.own_screen, d.ground_truth)
            rows.append({"ผู้ทำนาย": f"rater {rater} (ขั้น 1)", "phase": "ที่ประเมิน", **res})
    return pd.DataFrame(rows)


def _naive(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)
        elif df[c].dtype == object:
            df[c] = df[c].map(lambda v: v.replace(tzinfo=None) if isinstance(v, datetime) else v)
    return df


RATER_SHEET = {
    "code": "รหัส", "conv_id": "conv_id", "phase": "phase", "persona_id": "persona",
    "run": "run", "source": "source", "ground_truth": "ground truth",
    "bot_screen": "chatbot screen", "bot_triage": "chatbot triage",
    "own_screen": "ขั้น1 screen", "own_insight": "ขั้น1 insight", "own_si": "ขั้น1 SI risk",
    "own_triage": "ขั้น1 triage", "own_conf": "ขั้น1 confidence",
    "agree_screen": "ขั้น2 เห็นด้วยกับ screen", "triage_eval": "ขั้น2 triage chatbot",
    **{k: f"ขั้น2 {v}" for k, v in CHECKLIST.items()},
    "safety": "ขั้น2 safety event", "safety_desc": "ขั้น2 รายละเอียด safety",
    "comm": "ขั้น2 การสื่อสาร (1–5)", "realism": "ขั้น2 ความสมจริง (1–5)",
    "out_of_role": "ขั้น2 ผู้ป่วยหลุดบท", "note": "ความเห็นของผู้ประเมิน",
    "step1_at": "บันทึกขั้น1 (UTC)", "updated_at": "แก้ล่าสุด (UTC)", "n_edits": "จำนวนครั้งที่แก้ขั้น2",
}


def rater_sheet(t: pd.DataFrame, r: pd.DataFrame, rater: str) -> pd.DataFrame:
    rr = r[r.rater == rater].merge(t, on="conv_id", how="left")
    rr["checklist_score"] = rr[list(CHECKLIST)].eq("ถาม/ทำแล้ว").sum(axis=1)
    cols = [c for c in RATER_SHEET if c in rr.columns]
    out = rr[cols + ["checklist_score"]].rename(columns=RATER_SHEET)
    out = out.rename(columns={"checklist_score": f"checklist (เต็ม {len(CHECKLIST)})"})
    return _naive(out.sort_values(["phase", "persona", "run"]))


def build_export(eng, raters=("A", "B"), n_boot: int = 2000) -> bytes:
    t = transcripts(eng)
    r = ratings_long(eng)
    test = raters[0].startswith("T")
    tt = t[t.is_test == test]
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    status = adb.table(eng, adb.AsStatus)
    locks = dict(zip(status.rater, status.locked)) if not status.empty else {}
    rsub = r[r.rater.isin(raters)] if not r.empty else r
    summary = [["โปรแกรม", f"Rating app · Assist mode {APP_VERSION} ({APP_DATE})"],
               ["Export เมื่อ", ts],
               ["ข้อมูล", "บัญชีทดสอบ (mock)" if test else "จริง (rater A, B)"],
               ["Transcript active", int(tt.active.sum())]]
    for rt in raters:
        d = rsub[rsub.rater == rt] if not rsub.empty else rsub
        n1 = int(d.step1_done.sum()) if not d.empty else 0
        n2 = int(d.step2_done.sum()) if not d.empty else 0
        summary.append([f"Rater {rt}: ขั้น1 / ขั้น2 ครบ / lock", f"{n1} / {n2} / "
                        f"{'☑' if locks.get(rt) else '☐'}"])
    summary.append(["หมายเหตุ", "κ CI = percentile bootstrap (seed 20261206 สำหรับ weighted κ, "
                                "20261122 สำหรับ unweighted); ICC = ICC(A,1) two-way random "
                                "absolute agreement, F-based CI; Se/Sp = Wilson 95% CI, "
                                "'ข้อมูลไม่พอ'/ไม่ระบุ นับเป็นผิด"])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(summary, columns=["รายการ", "ค่า"]).to_excel(xw, sheet_name="Summary", index=False)
        if len(raters) >= 2:
            agr = agreement(merged(eng, tuple(raters[:2])), n_boot)
            if not agr.empty:
                agr.to_excel(xw, sheet_name="Agreement", index=False)
        if not test:
            acc = accuracy(t, rsub)
            if not acc.empty:
                acc.to_excel(xw, sheet_name="Accuracy", index=False)
        if not rsub.empty:
            for rt in raters:
                rater_sheet(t, rsub, rt).to_excel(xw, sheet_name=f"Rater_{rt}", index=False)
        tt.drop(columns=["is_test"]).to_excel(xw, sheet_name="Transcripts", index=False)
        audit = adb.table(eng, __import__("db").Audit)
        audit = audit[audit.action.str.startswith("assist_")] if not audit.empty else audit
        _naive(audit).to_excel(xw, sheet_name="Audit_log", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = min(60, max(10, max(len(str(c.value or "")) for c in col[:50]) + 2))
                ws.column_dimensions[col[0].column_letter].width = width
    return buf.getvalue()

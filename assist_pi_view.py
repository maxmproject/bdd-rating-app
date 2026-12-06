"""Assist mode PI page: import transcripts, assign, monitor, agreement/accuracy, export."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import assist_analysis as aa
import assist_db as adb
from assist_config import ASSIST_RUN2_FRAC, PHASES
from config import RATERS, TEST_RATERS

SAMPLE = Path(__file__).resolve().parent / "data" / "assist_sample_transcripts_V1.json"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def render(eng, user: dict):
    tabs = st.tabs(["1 · นำเข้า transcript", "2 · แจกและความคืบหน้า",
                    "3 · Agreement และ accuracy", "4 · Export"])
    with tabs[0]:
        _import_tab(eng, user)
    t = aa.transcripts(eng)
    with tabs[1]:
        _assign_tab(eng, user, t)
    with tabs[2]:
        _stats_tab(eng, t)
    with tabs[3]:
        _export_tab(eng)


# ------------------------------------------------------------------ 1 import
def _import_tab(eng, user):
    st.markdown("อัปโหลดไฟล์ JSON จากสคริปต์ runner (ดูรูปแบบใน README หรือดาวน์โหลดไฟล์ตัวอย่าง) "
                "อัปโหลดซ้ำได้ ระบบใช้ `conv_id` เป็นตัวระบุ และสร้างรหัสสุ่มที่ผู้ประเมินเห็นให้เอง")
    f = st.file_uploader("ไฟล์ transcripts (.json)", type=["json"], key="as_up")
    if f is not None and st.button("นำเข้า", type="primary", key="as_imp"):
        try:
            items = adb.parse_transcripts(f.getvalue())
        except ValueError as e:
            st.error(f"ไฟล์ไม่ถูกต้อง:\n\n{e}")
        else:
            res = adb.upsert_transcripts(eng, items, user["username"])
            st.success(f"เพิ่ม {res['added']} · อัปเดต {res['updated']} เรื่อง "
                       "· กดแจก transcript ใหม่ในแท็บ 2 ถ้ามีเรื่องเพิ่ม")
            if res["changed_rated"]:
                st.warning("บทสนทนาหรือสรุปของ chatbot เปลี่ยนหลังมีผู้ประเมินแล้ว: "
                           f"{', '.join(res['changed_rated'])} · ผลเดิมยังอยู่ "
                           "ถ้าต้องการให้ประเมินใหม่ ใช้ปุ่ม reset ในแท็บ 2")

    c1, c2 = st.columns(2)
    with c1:
        if SAMPLE.exists():
            st.download_button("ดาวน์โหลดไฟล์ตัวอย่าง (รูปแบบ JSON)", SAMPLE.read_bytes(),
                               file_name=SAMPLE.name, mime="application/json")
    with c2:
        if SAMPLE.exists() and st.button("โหลด transcript จำลองให้บัญชีทดสอบ (test1–5)",
                                         key="as_mock"):
            res = adb.upsert_transcripts(eng, adb.parse_transcripts(SAMPLE.read_bytes()),
                                         user["username"], is_test=True)
            st.success(f"บัญชีทดสอบเห็น transcript จำลอง {res['added'] + res['updated']} เรื่อง "
                       "(ไม่ปนกับข้อมูลจริง)")

    st.divider()
    st.markdown("**Ground truth จาก persona** (ถ้า JSON ไม่มี `ground_truth`): อัปโหลดไฟล์ personas "
                "xlsx ที่มีชีต `Persona_summary` คอลัมน์ `ID` และ `Ground truth`")
    g = st.file_uploader("ไฟล์ personas (.xlsx)", type=["xlsx"], key="as_gt")
    if g is not None and st.button("อัปเดต ground truth", key="as_gt_btn"):
        try:
            ps = pd.read_excel(g, sheet_name="Persona_summary", dtype=str)
            n = adb.set_ground_truth(eng, dict(zip(ps["ID"].str.strip(), ps["Ground truth"])),
                                     user["username"])
            st.success(f"อัปเดต ground truth {n} เรื่อง")
        except Exception as e:  # noqa: BLE001
            st.error(f"อ่านไฟล์ไม่ได้: {e}")

    t = aa.transcripts(eng)
    if t.empty:
        return
    st.divider()
    st.markdown(f"**Transcript ทั้งหมด {len(t)} เรื่อง** (จริง {int((~t.is_test).sum())}, "
                f"ทดสอบ {int(t.is_test.sum())}) · ข้อมูลส่วนนี้ PI เห็นคนเดียว")
    st.dataframe(t, hide_index=True, width="stretch", height=300)
    off = st.multiselect("ปิด/เปิดการใช้งาน (conv_id)", t.conv_id.tolist(), key="as_off")
    c3, c4 = st.columns(2)
    if off and c3.button("ปิดใช้งานที่เลือก", key="as_off_btn"):
        adb.set_active(eng, off, False, user["username"])
        st.rerun()
    if off and c4.button("เปิดใช้งานที่เลือก", key="as_on_btn"):
        adb.set_active(eng, off, True, user["username"])
        st.rerun()


# ------------------------------------------------------------------ 2 assign + progress
def _assign_tab(eng, user, t):
    real = t[~t.is_test & t.active] if not t.empty else t
    if real.empty:
        st.info("ยังไม่มี transcript จริง")
    else:
        st.markdown("**กฎการแจก** (ตาม concept V1): Pilot และ ชุดหลัก run 1 ให้ทั้ง A และ B · "
                    "ชุดหลัก run 2 สุ่มให้ทั้งคู่ตามสัดส่วนด้านล่าง · Phase 2 แบบ cross-blind "
                    "(เรื่องที่ A เล่นให้ B ประเมิน และกลับกัน)")
        c1, c2 = st.columns(2)
        frac = c1.number_input("สัดส่วน run 2 ที่ตรวจซ้ำ", 0.0, 1.0, ASSIST_RUN2_FRAC, 0.05,
                               key="as_frac")
        mix = c2.checkbox("Phase 2: ปน transcript ที่ LLM เล่น persona เดียวกัน "
                          "(rater ไม่รู้ว่าคนหรือ LLM เล่น)", value=True, key="as_mix")
        plan = adb.plan_assignment(real.assign(active=True), frac, mix)
        prev = pd.DataFrame([{"rater": r, "phase": PHASES[ph],
                              "จำนวน": int(real[real.conv_id.isin(plan[r]) & (real.phase == ph)]
                                           .shape[0])}
                             for r in RATERS for ph in PHASES])
        st.dataframe(prev.pivot(index="phase", columns="rater", values="จำนวน"), width="stretch")
        if st.button("บันทึกการแจกตามกฎนี้", type="primary", key="as_assign"):
            res = adb.apply_assignment(eng, plan, user["username"])
            st.success(f"แจกแล้ว: A {res['A']} · B {res['B']} เรื่อง (ผลที่ประเมินไปแล้วไม่ถูกลบ)")

    st.divider()
    st.markdown("**ความคืบหน้า**")
    r = aa.ratings_long(eng)
    rows = []
    for rt in RATERS + TEST_RATERS:
        ids = adb.assigned_ids(eng, rt, TEST_RATERS)
        d = r[(r.rater == rt) & r.conv_id.isin(ids)] if not r.empty else r
        rows.append({"rater": rt, "ได้รับ": len(ids),
                     "ขั้น 1": int(d.step1_done.sum()) if not d.empty else 0,
                     "ครบ 2 ขั้น": int(d.step2_done.sum()) if not d.empty else 0,
                     "lock": "🔒" if adb.is_locked(eng, rt) else ""})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    with st.expander("ปลด lock / reset ผลรายเรื่อง / ล้างข้อมูลทดสอบ"):
        c1, c2 = st.columns(2)
        rt = c1.selectbox("Rater", RATERS + TEST_RATERS, key="as_unlock_r")
        reason = c2.text_input("เหตุผล (บังคับ)", key="as_unlock_reason")
        if st.button("ปลด lock", disabled=not reason.strip(), key="as_unlock"):
            adb.set_lock(eng, rt, False, user["username"], reason.strip())
            st.success(f"ปลด lock {rt} แล้ว")
        if not t.empty:
            cids = st.multiselect("Reset ผลของ rater นี้ (conv_id) ให้ประเมินใหม่ทั้ง 2 ขั้น",
                                  t.conv_id.tolist(), key="as_reset_ids")
            if cids and st.button("Reset ผลที่เลือก", disabled=not reason.strip(), key="as_reset"):
                n = adb.reset_ratings(eng, rt, cids, user["username"], reason.strip())
                st.success(f"ลบ {n} ผล (สำเนาเก็บใน audit log)")
        if st.button("ล้างผลของบัญชีทดสอบทั้งหมด (T1–T5)", key="as_clear_test"):
            n = adb.clear_test(eng, TEST_RATERS, user["username"])
            st.success(f"ลบ {n} ผลของบัญชีทดสอบ")


# ------------------------------------------------------------------ 3 stats
def _stats_tab(eng, t):
    m = aa.merged(eng)
    st.markdown("**Inter-rater agreement (A vs B)** · ใช้เฉพาะเรื่องที่ทั้งสองคนทำครบขั้นนั้น")
    if m.empty:
        st.info("ยังไม่มีผลประเมิน")
    else:
        n_boot = st.select_slider("Bootstrap", [200, 1000, 2000], value=200, key="as_nboot",
                                  help="หน้าจอใช้ 200 รอบเพื่อความเร็ว · ไฟล์ export ใช้ 2000")
        st.dataframe(aa.agreement(m, n_boot).round(3), hide_index=True, width="stretch")
        st.caption("Phase 2 แบบ cross-blind ไม่มีเรื่องที่ทั้งสองคนประเมินร่วมกัน "
                   "จึงไม่เข้าตารางนี้")
    st.markdown("**ความแม่นยำเทียบ ground truth ของ persona** (Wilson 95% CI)")
    if t.empty or not t.ground_truth.isin(["BDD+", "BDD−"]).any():
        st.info("ยังไม่มี ground truth")
    else:
        st.dataframe(aa.accuracy(t, aa.ratings_long(eng)).round(3), hide_index=True,
                     width="stretch")


# ------------------------------------------------------------------ 4 export
def _export_tab(eng):
    st.markdown("ไฟล์ Excel: Summary, Agreement, Accuracy, Rater_A, Rater_B, Transcripts, Audit_log")
    if st.button("สร้างไฟล์ Excel (ข้อมูลจริง)", key="as_exp"):
        st.download_button("ดาวน์โหลด", aa.build_export(eng, tuple(RATERS)),
                           file_name=f"BDD_Assist_rating_{datetime.now():%Y%m%d_%H%M}.xlsx",
                           mime=XLSX)
    st.divider()
    if st.button("สร้างไฟล์ Excel ของบัญชีทดสอบ", key="as_exp_t"):
        st.download_button("ดาวน์โหลด (บัญชีทดสอบ)", aa.build_export(eng, tuple(TEST_RATERS)),
                           file_name=f"BDD_Assist_rating_TEST_{datetime.now():%Y%m%d_%H%M}.xlsx",
                           mime=XLSX)

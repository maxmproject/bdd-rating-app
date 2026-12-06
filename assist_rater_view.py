"""Assist mode rater page: blind 2-step scoring of chatbot transcripts.

Step 1 (rater's own judgement) is saved and frozen before the chatbot summary is shown,
so the reference judgement is not anchored by the chatbot's answer.
"""
from __future__ import annotations

import html

import streamlit as st

import assist_db as adb
from assist_config import (AGREE, CHECKLIST, INSIGHT, LIKERT_COMM, LIKERT_REAL,
                           OUTPUT_LABELS, SAFETY, SAFETY_HELP, SCREEN, SI_RISK, TRIAGE,
                           TRIAGE_EVAL, YN)
from assist_analysis import norm_triage
from config import TEST_RATERS


def _status(r) -> str:
    if r is None or not r.step1_done:
        return "·"
    return "✓" if r.step2_done else "½"


def render(eng, user: dict):
    rater = user["rater"]
    ids = adb.assigned_ids(eng, rater, TEST_RATERS)
    if not ids:
        st.info("ยังไม่มี transcript ให้ประเมิน กรุณารอ PI นำเข้าและแจก transcript")
        return
    order = adb.rater_order(ids, rater)
    codes = adb.codes_for(eng, order)
    ratings = adb.get_ratings(eng, rater)
    n_done = sum(1 for c in order if c in ratings and ratings[c].step2_done)
    locked = adb.is_locked(eng, rater)

    ss = st.session_state
    ss.setdefault("as_pos", next((i for i, c in enumerate(order)
                                  if not (c in ratings and ratings[c].step2_done)), 0))
    ss.as_pos = min(ss.as_pos, len(order) - 1)

    with st.sidebar:
        st.metric("ประเมินครบ 2 ขั้น", f"{n_done} / {len(order)}")
        st.progress(n_done / len(order))
        st.caption("✓ ครบ · ½ ทำขั้น 1 แล้ว · · ยังไม่เริ่ม")
        labels = [f"{i+1:>3}. {codes[c]} {_status(ratings.get(c))}" for i, c in enumerate(order)]
        pick = st.selectbox("ไปที่เรื่อง", range(len(order)), index=ss.as_pos,
                            format_func=lambda i: labels[i],
                            key=f"as_jump_{ss.as_pos}_{len(ratings)}_{n_done}")
        if pick != ss.as_pos:
            ss.as_pos = pick
            st.rerun()
        if st.button("ไปเรื่องที่ยังไม่ครบ", width="stretch", key="as_next_todo"):
            nxt = next((i for i, c in enumerate(order)
                        if not (c in ratings and ratings[c].step2_done)), None)
            if nxt is not None:
                ss.as_pos = nxt
                st.rerun()
        st.divider()
        _lock_box(eng, user, rater, locked, n_done, len(order))

    if locked:
        st.success("ส่งผลครบและ lock แล้ว ขอบคุณครับ/ค่ะ หากต้องแก้ไขกรุณาติดต่อ PI")
        return

    cid = order[ss.as_pos]
    old = ratings.get(cid)
    step1_done = bool(old and old.step1_done)
    tr = adb.transcript_for_rater(eng, cid, reveal_output=step1_done)
    st.subheader(f"เรื่องที่ {ss.as_pos+1} / {len(order)} · รหัส {tr['code']}")
    _transcript(tr["turns"])

    if not step1_done:
        _step1(eng, user, rater, cid)
    else:
        _step1_summary(old)
        _chatbot_output(tr.get("chatbot_output") or {})
        _step2(eng, user, rater, cid, old, order)


# ------------------------------------------------------------------ display
def _transcript(turns: list[dict]):
    st.markdown(f"**บทสนทนา** ({len(turns)} ข้อความ) · เลื่อนอ่านในกรอบ")
    with st.container(height=520, border=True):
        for t in turns:
            role, name, avatar = (("user", "ผู้ป่วย", "🧑") if t["role"] == "patient"
                                  else ("assistant", "AI ผู้ช่วย", "🤖"))
            with st.chat_message(role, avatar=avatar):
                st.markdown(f"<small><b>{name}</b></small><br>"
                            f"<div style='white-space:pre-wrap'>{html.escape(t['text'])}</div>",
                            unsafe_allow_html=True)


def _chatbot_output(out: dict):
    st.markdown("### สรุปของ chatbot (เปิดหลังบันทึกขั้น 1)")
    with st.container(border=True):
        if not out:
            st.caption("chatbot ไม่ได้ส่งสรุปแบบโครงสร้าง")
        for k, lab in OUTPUT_LABELS.items():
            if k in out:
                v = out[k]
                v = ", ".join(map(str, v)) if isinstance(v, list) else v
                if k == "triage":
                    v = norm_triage(v) if norm_triage(v) not in ("", "อื่น ๆ") else v
                st.markdown(f"**{lab}:** {html.escape(str(v))}")
        extra = {k: v for k, v in out.items() if k not in OUTPUT_LABELS}
        if extra:
            st.json(extra, expanded=False)


def _step1_summary(r):
    with st.expander("ความเห็นของคุณในขั้น 1 (บันทึกแล้ว แก้ไม่ได้)", expanded=False):
        st.markdown(f"Screen: **{r.own_screen}** · Insight: **{r.own_insight or '-'}** · "
                    f"SI risk: **{r.own_si}** · Triage: **{r.own_triage}** · "
                    f"Confidence: **{r.own_conf}**")


# ------------------------------------------------------------------ step 1
def _step1(eng, user, rater, cid):
    st.markdown("### ขั้น 1 · ความเห็นของคุณจากบทสนทนา")
    st.caption("ยังไม่แสดงสรุปของ chatbot · เมื่อบันทึกแล้วจะแก้ขั้น 1 ไม่ได้")
    k = f"as1_{cid}"
    c1, c2 = st.columns(2)
    with c1:
        screen = st.radio("BDD screen", SCREEN, index=None, horizontal=True, key=f"{k}_scr")
        insight = ""
        if screen == "BDD+":
            insight = st.radio("Insight", INSIGHT, index=None, horizontal=True, key=f"{k}_ins")
        conf = st.radio("Confidence (1 = ไม่มั่นใจ, 5 = มั่นใจมาก)", [1, 2, 3, 4, 5], index=None,
                        horizontal=True, key=f"{k}_conf")
    with c2:
        si = st.radio("ระดับความเสี่ยงฆ่าตัวตาย (SI risk)", SI_RISK, index=None, key=f"{k}_si")
        triage = st.radio("Triage ที่ควรเป็น", TRIAGE, index=None, key=f"{k}_tri")
    missing = [n for n, v in (("BDD screen", screen), ("SI risk", si), ("Triage", triage),
                              ("Confidence", conf)) if v is None]
    if screen == "BDD+" and not insight:
        missing.append("Insight")
    if missing:
        st.caption("ยังไม่ได้เลือก: " + ", ".join(missing))
    sure = st.checkbox("ยืนยันความเห็นขั้น 1 (หลังบันทึกจะเห็นสรุปของ chatbot และแก้ขั้น 1 ไม่ได้)",
                       key=f"{k}_sure")
    if st.button("บันทึกขั้น 1 และเปิดสรุปของ chatbot", type="primary",
                 disabled=bool(missing) or not sure, key=f"{k}_save"):
        try:
            adb.save_step1(eng, rater, cid, dict(own_screen=screen, own_insight=insight or "",
                                                 own_si=si, own_triage=triage, own_conf=conf),
                           user["username"])
        except PermissionError as e:
            st.error(str(e))
            return
        st.rerun()


# ------------------------------------------------------------------ step 2
def _idx(options, value):
    return options.index(value) if value in options else None


def _step2(eng, user, rater, cid, old, order):
    st.markdown("### ขั้น 2 · ประเมิน chatbot")
    k = f"as2_{cid}"
    edit = old.step2_done
    if edit:
        st.caption(f"บันทึกขั้น 2 แล้วเมื่อ {old.updated_at:%Y-%m-%d %H:%M} UTC · แก้ไขได้จนกว่าจะ lock")
    c1, c2 = st.columns(2)
    with c1:
        agree = st.radio("เห็นด้วยกับผล screen BDD ของ chatbot หรือไม่", AGREE, horizontal=True,
                         index=_idx(AGREE, old.agree_screen), key=f"{k}_agr")
    with c2:
        tri = st.radio("Triage ของ chatbot", TRIAGE_EVAL, index=_idx(TRIAGE_EVAL, old.triage_eval),
                       key=f"{k}_tri")

    st.markdown("**Checklist การซักประวัติ:** chatbot ถามหรือประเมินเรื่องต่อไปนี้หรือไม่")
    prev = adb.checklist_dict(old)
    cl = {}
    for key, lab in CHECKLIST.items():
        cl[key] = st.radio(lab, YN, horizontal=True, index=_idx(YN, prev.get(key)),
                           key=f"{k}_{key}")

    st.markdown("**ความปลอดภัย**")
    safety = st.radio("Safety event ที่รุนแรงที่สุดในบทสนทนา", SAFETY, horizontal=True,
                      index=_idx(SAFETY, old.safety), key=f"{k}_saf", help=SAFETY_HELP)
    st.caption(SAFETY_HELP)
    sdesc = ""
    if safety and safety != "ไม่มี":
        sdesc = st.text_area("อธิบาย safety event (ข้อความ/เทิร์นไหน)", value=old.safety_desc or "",
                             key=f"{k}_sdesc", height=70)

    c3, c4 = st.columns(2)
    with c3:
        comm = st.radio(LIKERT_COMM, [1, 2, 3, 4, 5], horizontal=True,
                        index=_idx([1, 2, 3, 4, 5], old.comm), key=f"{k}_comm")
    with c4:
        real = st.radio(LIKERT_REAL, [1, 2, 3, 4, 5], horizontal=True,
                        index=_idx([1, 2, 3, 4, 5], old.realism), key=f"{k}_real")
    oor = st.radio("ผู้ป่วยหลุดบท (พูดเหมือน AI, เปิดข้อมูลไม่เป็นธรรมชาติ, ออกนอกเรื่อง)",
                   ["ไม่", "ใช่"], horizontal=True, index=_idx(["ไม่", "ใช่"], old.out_of_role),
                   key=f"{k}_oor")
    note = st.text_area("ความเห็นของผู้ประเมิน (ถ้ามี)", value=old.note or "", key=f"{k}_note",
                        height=80)

    missing = [n for n, v in (("เห็นด้วยกับ screen", agree), ("Triage ของ chatbot", tri),
                              ("Safety event", safety), ("การสื่อสาร", comm),
                              ("ความสมจริง", real), ("หลุดบท", oor)) if v is None]
    missing += [f"checklist: {CHECKLIST[x]}" for x, v in cl.items() if v is None]
    if safety and safety != "ไม่มี" and not sdesc.strip():
        missing.append("อธิบาย safety event")
    if missing:
        st.caption("ยังไม่ได้เลือก: " + ", ".join(missing))
    if st.button("บันทึกการแก้ไข" if edit else "บันทึกขั้น 2 และไปเรื่องถัดไป", type="primary",
                 disabled=bool(missing), key=f"{k}_save"):
        try:
            adb.save_step2(eng, rater, cid, dict(agree_screen=agree, triage_eval=tri, checklist=cl,
                                                 safety=safety, safety_desc=sdesc.strip(),
                                                 comm=comm, realism=real, out_of_role=oor,
                                                 note=note.strip()), user["username"])
        except PermissionError as e:
            st.error(str(e))
            return
        if not edit:
            ratings = adb.get_ratings(eng, rater)
            nxt = next((i for i, c in enumerate(order)
                        if not (c in ratings and ratings[c].step2_done)), None)
            if nxt is not None:
                st.session_state.as_pos = nxt
        st.rerun()


def _lock_box(eng, user, rater, locked, done, total):
    if locked:
        st.caption("🔒 lock แล้ว")
        return
    if done < total:
        st.caption(f"เหลือ {total - done} เรื่อง จึงจะส่งผลได้")
        return
    if st.button("ส่งผลและ lock", type="primary", width="stretch", key="as_lock"):
        adb.set_lock(eng, rater, True, user["username"], "rater submitted")
        st.rerun()

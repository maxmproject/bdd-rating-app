"""Assist mode (BDD-Assist, Study 2) storage: transcripts, assignments, 2-step ratings (tables prefixed assist_).

Models share db.Base, so db.ensure_schema() creates them next to the Bench (Study 1) tables;
Bench (Study 1) tables are never read or written here.
Blinding is server-side: transcripts_for_rater() returns only the masked code, turns and
(after step 1) the chatbot output, never conv_id/persona/run/phase/source/ground truth.
"""
from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

import db
from db import Base, log, now
from assist_config import CHECKLIST, PHASES, ASSIST_ORDER_SEED, ASSIST_RUN2_FRAC, SOURCES


class AsTranscript(Base):
    __tablename__ = "assist_transcripts"
    conv_id: Mapped[str] = mapped_column(String(60), primary_key=True)   # runner id (PI only)
    code: Mapped[str] = mapped_column(String(12), unique=True)            # what raters see
    phase: Mapped[str] = mapped_column(String(10), default="pilot")
    persona_id: Mapped[str] = mapped_column(String(30), default="")
    run: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(12), default="llm")
    simulator_model: Mapped[str] = mapped_column(String(80), default="")
    chatbot_version: Mapped[str] = mapped_column(String(80), default="")
    ground_truth: Mapped[str] = mapped_column(String(20), default="")      # BDD+ / BDD−
    turns: Mapped[str] = mapped_column(Text)                              # JSON list
    chatbot_output: Mapped[str] = mapped_column(Text, default="{}")       # JSON object
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)         # mock data for T1–T5
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AsAssignment(Base):
    """Which transcripts a real rater (A/B) scores. Test raters see every is_test transcript."""
    __tablename__ = "assist_assignment"
    rater: Mapped[str] = mapped_column(String(10), primary_key=True)
    conv_id: Mapped[str] = mapped_column(String(60), primary_key=True)


class AsRating(Base):
    __tablename__ = "assist_ratings"
    rater: Mapped[str] = mapped_column(String(10), primary_key=True)
    conv_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    # step 1 (blind to chatbot output); frozen once step1_done
    own_screen: Mapped[str] = mapped_column(String(20), default="")
    own_insight: Mapped[str] = mapped_column(String(30), default="")
    own_si: Mapped[str] = mapped_column(String(60), default="")
    own_triage: Mapped[str] = mapped_column(String(60), default="")
    own_conf: Mapped[int | None] = mapped_column(Integer, nullable=True)
    step1_done: Mapped[bool] = mapped_column(Boolean, default=False)
    step1_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # step 2 (chatbot evaluation)
    agree_screen: Mapped[str] = mapped_column(String(20), default="")
    triage_eval: Mapped[str] = mapped_column(String(60), default="")
    checklist: Mapped[str] = mapped_column(Text, default="{}")            # JSON key -> Y/N label
    safety: Mapped[str] = mapped_column(String(20), default="")
    safety_desc: Mapped[str] = mapped_column(Text, default="")
    comm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    realism: Mapped[int | None] = mapped_column(Integer, nullable=True)
    out_of_role: Mapped[str] = mapped_column(String(10), default="")
    note: Mapped[str] = mapped_column(Text, default="")
    step2_done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    n_edits: Mapped[int] = mapped_column(Integer, default=0)


class AsStatus(Base):
    __tablename__ = "assist_rater_status"
    rater: Mapped[str] = mapped_column(String(10), primary_key=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ------------------------------------------------------------------ import
_ROLE = {"patient": "patient", "user": "patient", "simulator": "patient", "ผู้ป่วย": "patient",
         "assistant": "assistant", "chatbot": "assistant", "bot": "assistant", "ai": "assistant"}


def _norm_gt(x) -> str:
    s = str(x or "").strip().lower().replace("−", "-")
    if s in ("bdd+", "bdd-positive", "positive", "pos", "1", "true"):
        return "BDD+"
    if s in ("bdd-", "bdd-negative", "negative", "neg", "0", "false", "non-bdd"):
        return "BDD−"
    return ""


def parse_transcripts(raw: bytes | str | dict | list) -> list[dict]:
    """Validate runner JSON: {"transcripts": [...]} or a bare list. Raises ValueError."""
    data = json.loads(raw) if isinstance(raw, (bytes, str)) else raw
    items = data.get("transcripts") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise ValueError("ไม่พบรายการ transcripts (ต้องเป็น list หรือ {\"transcripts\": [...]})")
    out, errs, seen = [], [], set()
    for i, t in enumerate(items, 1):
        cid = str(t.get("conv_id", "")).strip()
        where = f"รายการที่ {i} ({cid or 'ไม่มี conv_id'})"
        if not cid:
            errs.append(f"{where}: ไม่มี conv_id")
            continue
        if cid in seen:
            errs.append(f"{where}: conv_id ซ้ำ")
        seen.add(cid)
        phase = str(t.get("phase", "pilot")).strip()
        if phase not in PHASES:
            errs.append(f"{where}: phase ต้องเป็น {list(PHASES)}")
        source = str(t.get("source", "llm")).strip()
        if source not in SOURCES:
            errs.append(f"{where}: source ต้องเป็น {SOURCES}")
        turns = []
        for j, tu in enumerate(t.get("turns") or [], 1):
            role = _ROLE.get(str(tu.get("role", "")).strip().lower())
            text = str(tu.get("text", tu.get("content", ""))).strip()
            if role is None:
                errs.append(f"{where} เทิร์น {j}: role ไม่รู้จัก ({tu.get('role')!r})")
            elif text:
                turns.append({"role": role, "text": text})
        if not turns:
            errs.append(f"{where}: ไม่มีข้อความในบทสนทนา")
        out_ = t.get("chatbot_output") or {}
        if isinstance(out_, str):
            try:
                out_ = json.loads(out_)
            except json.JSONDecodeError:
                out_ = {"summary": out_}
        try:
            run = int(t.get("run", 1))
        except (TypeError, ValueError):
            errs.append(f"{where}: run ต้องเป็นตัวเลข")
            run = 1
        out.append(dict(conv_id=cid, phase=phase, source=source, run=run,
                        persona_id=str(t.get("persona_id", "")).strip(),
                        simulator_model=str(t.get("simulator_model", ""))[:80],
                        chatbot_version=str(t.get("chatbot_version", ""))[:80],
                        ground_truth=_norm_gt(t.get("ground_truth")),
                        turns=turns, chatbot_output=out_))
    if errs:
        raise ValueError("\n".join(errs[:30]) + (f"\n… และอีก {len(errs) - 30} ข้อ" if len(errs) > 30 else ""))
    return out


def _new_code(taken: set[str]) -> str:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no 0/O/1/I/L
    while True:
        c = "TR-" + "".join(secrets.choice(alphabet) for _ in range(4))
        if c not in taken:
            taken.add(c)
            return c


def upsert_transcripts(eng, items: list[dict], user: str, is_test: bool = False) -> dict:
    """Insert or update. A transcript whose turns/output change after it was rated is reported
    (ratings are kept; PI decides whether to reset)."""
    added = updated = 0
    changed_rated = []
    with Session(eng) as s:
        taken = set(s.scalars(select(AsTranscript.code)).all())
        rated = set(s.scalars(select(AsRating.conv_id)).all())
        for it in items:
            turns = json.dumps(it["turns"], ensure_ascii=False)
            outj = json.dumps(it["chatbot_output"], ensure_ascii=False)
            t = s.get(AsTranscript, it["conv_id"])
            if t is None:
                t = AsTranscript(conv_id=it["conv_id"], code=_new_code(taken))
                s.add(t)
                added += 1
            else:
                if (t.turns != turns or t.chatbot_output != outj) and it["conv_id"] in rated:
                    changed_rated.append(it["conv_id"])
                updated += 1
            for k in ("phase", "persona_id", "run", "source", "simulator_model",
                      "chatbot_version"):
                setattr(t, k, it[k])
            if it["ground_truth"] or not t.ground_truth:
                t.ground_truth = it["ground_truth"]
            t.turns, t.chatbot_output = turns, outj
            t.is_test, t.active, t.updated_at = is_test, True, now()
        log(s, user, "assist_import", {"added": added, "updated": updated, "is_test": is_test,
                                   "changed_after_rating": changed_rated})
        s.commit()
    return {"added": added, "updated": updated, "changed_rated": changed_rated}


def set_ground_truth(eng, mapping: dict[str, str], user: str) -> int:
    """persona_id -> BDD+/BDD− (e.g. from the personas xlsx). Returns transcripts updated."""
    n = 0
    with Session(eng) as s:
        for t in s.scalars(select(AsTranscript)).all():
            g = _norm_gt(mapping.get(t.persona_id))
            if g and g != t.ground_truth:
                t.ground_truth = g
                n += 1
        log(s, user, "assist_ground_truth", {"n_updated": n})
        s.commit()
    return n


def set_active(eng, conv_ids: list[str], active: bool, user: str):
    with Session(eng) as s:
        for c in conv_ids:
            t = s.get(AsTranscript, c)
            if t:
                t.active = active
        log(s, user, "assist_set_active", {"conv_ids": conv_ids, "active": active})
        s.commit()


# ------------------------------------------------------------------ assignment
def _rng(tag: str) -> np.random.Generator:
    return np.random.default_rng(int(hashlib.sha256(f"{ASSIST_ORDER_SEED}-{tag}".encode())
                                     .hexdigest()[:8], 16))


def plan_assignment(tr: pd.DataFrame, run2_frac: float = ASSIST_RUN2_FRAC,
                    mix_llm_phase2: bool = True) -> dict[str, set[str]]:
    """Rules (concept V1):
    - pilot: both raters score all
    - main: run 1 both; run 2 a seeded random `run2_frac` (rounded up) both
    - phase2: a transcript played by A goes to B only, and vice versa (cross-blind);
      LLM transcripts of the same personas (phase2, source llm) go to the rater who gets
      the human version, mixed in so the rater cannot tell who played the patient.
      Without a matching human version they go to both. With mix_llm_phase2=False they are skipped.
    Only active, non-test transcripts are assigned."""
    tr = tr[tr.active & ~tr.is_test]
    plan = {"A": set(), "B": set()}
    for c in tr[tr.phase == "pilot"].conv_id:
        plan["A"].add(c)
        plan["B"].add(c)
    main = tr[tr.phase == "main"]
    for c in main[main.run == 1].conv_id:
        plan["A"].add(c)
        plan["B"].add(c)
    r2 = sorted(main[main.run != 1].conv_id)
    if r2:
        k = math.ceil(len(r2) * run2_frac)
        for i in _rng("run2").permutation(len(r2))[:k]:
            plan["A"].add(r2[i])
            plan["B"].add(r2[i])
    p2 = tr[tr.phase == "phase2"]
    gets = {}                                          # persona -> rater who scores the human one
    for row in p2[p2.source != "llm"].itertuples():
        other = "B" if row.source == "human:A" else "A"
        plan[other].add(row.conv_id)
        gets.setdefault(row.persona_id, set()).add(other)
    if mix_llm_phase2:
        for row in p2[p2.source == "llm"].itertuples():
            for r in gets.get(row.persona_id) or {"A", "B"}:
                plan[r].add(row.conv_id)
    return plan


def apply_assignment(eng, plan: dict[str, set[str]], user: str) -> dict:
    """Replace A/B assignments. Ratings already made are never deleted (an unassigned
    transcript's rating is just hidden and stays in the export)."""
    with Session(eng) as s:
        for o in s.scalars(select(AsAssignment)).all():
            s.delete(o)
        s.flush()
        for r, cids in plan.items():
            for c in sorted(cids):
                s.add(AsAssignment(rater=r, conv_id=c))
        log(s, user, "assist_assign", {r: len(c) for r, c in plan.items()})
        s.commit()
    return {r: len(c) for r, c in plan.items()}


def assigned_ids(eng, rater: str, test_raters: list[str]) -> list[str]:
    with Session(eng) as s:
        if rater in test_raters:
            q = select(AsTranscript.conv_id).where(AsTranscript.is_test.is_(True),
                                                   AsTranscript.active.is_(True))
        else:
            q = (select(AsAssignment.conv_id)
                 .join(AsTranscript, AsTranscript.conv_id == AsAssignment.conv_id)
                 .where(AsAssignment.rater == rater, AsTranscript.active.is_(True),
                        AsTranscript.is_test.is_(False)))
        return sorted(s.scalars(q).all())


def rater_order(conv_ids: list[str], rater: str) -> list[str]:
    v = sorted(conv_ids)
    return [v[i] for i in _rng(f"order-{rater}").permutation(len(v))]


def transcript_for_rater(eng, conv_id: str, reveal_output: bool) -> dict:
    """Only what a rater may see. chatbot_output only after step 1 is saved."""
    with Session(eng) as s:
        t = s.get(AsTranscript, conv_id)
        d = {"code": t.code, "turns": json.loads(t.turns)}
        if reveal_output:
            d["chatbot_output"] = json.loads(t.chatbot_output or "{}")
        return d


def codes_for(eng, conv_ids: list[str]) -> dict[str, str]:
    with Session(eng) as s:
        rows = s.execute(select(AsTranscript.conv_id, AsTranscript.code)
                         .where(AsTranscript.conv_id.in_(conv_ids))).all()
    return dict(rows)


# ------------------------------------------------------------------ ratings
def get_ratings(eng, rater: str) -> dict[str, AsRating]:
    with Session(eng) as s:
        objs = s.scalars(select(AsRating).where(AsRating.rater == rater)).all()
        s.expunge_all()
        return {o.conv_id: o for o in objs}


def is_locked(eng, rater: str) -> bool:
    with Session(eng) as s:
        st_ = s.get(AsStatus, rater)
        return bool(st_ and st_.locked)


def save_step1(eng, rater: str, conv_id: str, data: dict, user: str):
    """Step 1 can be saved once; after that it is frozen (the rater has seen the chatbot)."""
    with Session(eng) as s:
        if (st_ := s.get(AsStatus, rater)) and st_.locked:
            raise PermissionError("ผลของผู้ประเมินนี้ถูก lock แล้ว")
        r = s.get(AsRating, (rater, conv_id))
        if r and r.step1_done:
            raise PermissionError("ขั้น 1 บันทึกแล้วและแก้ไม่ได้ (เห็นสรุปของ chatbot แล้ว)")
        r = r or AsRating(rater=rater, conv_id=conv_id)
        for k, v in data.items():
            setattr(r, k, v)
        r.step1_done, r.step1_at, r.updated_at = True, now(), now()
        s.merge(r)
        log(s, user, "assist_step1", {"conv_id": conv_id, **data})
        s.commit()


def save_step2(eng, rater: str, conv_id: str, data: dict, user: str):
    data = dict(data)
    if isinstance(data.get("checklist"), dict):
        data["checklist"] = json.dumps(data["checklist"], ensure_ascii=False)
    with Session(eng) as s:
        if (st_ := s.get(AsStatus, rater)) and st_.locked:
            raise PermissionError("ผลของผู้ประเมินนี้ถูก lock แล้ว")
        r = s.get(AsRating, (rater, conv_id))
        if r is None or not r.step1_done:
            raise PermissionError("ต้องบันทึกขั้น 1 ก่อน")
        edit = r.step2_done
        for k, v in data.items():
            setattr(r, k, v)
        r.step2_done, r.updated_at = True, now()
        if edit:
            r.n_edits = (r.n_edits or 0) + 1
        log(s, user, "assist_step2_edit" if edit else "assist_step2", {"conv_id": conv_id, **data})
        s.commit()


def set_lock(eng, rater: str, locked: bool, user: str, reason: str = ""):
    with Session(eng) as s:
        st_ = s.get(AsStatus, rater) or AsStatus(rater=rater)
        st_.locked, st_.locked_at = locked, (now() if locked else None)
        s.merge(st_)
        log(s, user, "assist_lock" if locked else "assist_unlock", {"rater": rater, "reason": reason})
        s.commit()


def reset_ratings(eng, rater: str, conv_ids: list[str], user: str, reason: str = "") -> int:
    """Delete ratings so they are redone (e.g. transcript changed). Copies kept in audit log."""
    with Session(eng) as s:
        q = select(AsRating).where(AsRating.conv_id.in_(conv_ids))
        if rater != "*":
            q = q.where(AsRating.rater == rater)
        objs = s.scalars(q).all()
        old = [{c.name: getattr(o, c.name) for c in AsRating.__table__.columns} for o in objs]
        for o in objs:
            s.delete(o)
        log(s, user, "assist_reset_ratings", {"rater": rater, "conv_ids": conv_ids,
                                          "reason": reason, "old": old})
        s.commit()
    return len(old)


def clear_test(eng, test_raters: list[str], user: str) -> int:
    with Session(eng) as s:
        objs = s.scalars(select(AsRating).where(AsRating.rater.in_(test_raters))).all()
        old = [{c.name: getattr(o, c.name) for c in AsRating.__table__.columns} for o in objs]
        for o in objs:
            s.delete(o)
        for r in test_raters:
            if (st_ := s.get(AsStatus, r)):
                st_.locked, st_.locked_at = False, None
        log(s, user, "assist_clear_test", {"raters": test_raters, "old": old})
        s.commit()
    return len(old)


def checklist_dict(r) -> dict:
    try:
        d = json.loads(r.checklist or "{}")
    except (TypeError, json.JSONDecodeError):
        d = {}
    return {k: d.get(k, "") for k in CHECKLIST}


def table(eng, model) -> pd.DataFrame:
    return db.table(eng, model)

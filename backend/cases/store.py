"""Fraud cases (NRM-14, NRM-17).

A case opens automatically when the policy engine sends a payment to REVIEW or BLOCK. It keeps a
pseudonymized snapshot of what the pipeline saw (entity references are keyed digests, IPs are
masked), a timeline of everything that happened to it, and the analyst's outcome label, which is
separate from the workflow status:

    status:  open -> under_review -> resolved
    outcome: confirmed_fraud | legitimate | disputed | unknown   (set on resolve)

No raw card, customer or device identifiers are stored.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import JSON, Column, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import declarative_base

from backend.db import engine_and_sessions
from backend.runtime_env import is_test_env

Base = declarative_base()

STATUSES = ("open", "under_review", "resolved")
OUTCOMES = ("confirmed_fraud", "legitimate", "disputed", "unknown")


class CaseModel(Base):
    __tablename__ = "fraud_cases"
    __table_args__ = (UniqueConstraint("tenant_id", "event_id", name="ux_fraud_cases_event"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    case_id = Column(String(40), unique=True, nullable=False)
    tenant_id = Column(String(128), nullable=False, index=True)
    event_id = Column(String(128), nullable=False)
    audit_id = Column(String(200), nullable=True)
    decision = Column(String(16), nullable=False)
    severity = Column(String(16), nullable=False)
    status = Column(String(16), nullable=False, default="open")
    outcome = Column(String(20), nullable=True)
    assignee = Column(String(128), nullable=True)
    data_mode = Column(String(32), nullable=True)
    created_at = Column(Float, nullable=False)
    updated_at = Column(Float, nullable=False)
    snapshot = Column(JSON, nullable=False)


class CaseEventModel(Base):
    __tablename__ = "fraud_case_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    case_id = Column(String(40), nullable=False, index=True)
    tenant_id = Column(String(128), nullable=False)
    ts = Column(Float, nullable=False)
    actor = Column(String(128), nullable=False)
    kind = Column(String(32), nullable=False)
    detail = Column(JSON, nullable=False)


class AgentRunModel(Base):
    __tablename__ = "agent_runs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(40), unique=True, nullable=False)
    case_id = Column(String(40), nullable=False, index=True)
    tenant_id = Column(String(128), nullable=False, index=True)
    status = Column(String(16), nullable=False)
    started_at = Column(Float, nullable=False)
    finished_at = Column(Float, nullable=True)
    trace = Column(JSON, nullable=False)
    report = Column(JSON, nullable=True)


def _ref_key() -> bytes:
    # Keyed digests so references cannot be reversed by hashing guessed ids. Falls back to a fixed
    # dev key only in test mode.
    key = os.getenv("NETVRIO_PSEUDONYM_KEY") or os.getenv("FINGERPRINT_HMAC_SECRET") or ""
    if not key and is_test_env():
        key = "netvrio-test-pseudonym-key"
    return key.encode("utf-8")


def pseudonym(kind: str, value: Optional[str]) -> Optional[str]:
    """Stable, non-reversible reference for an identifier, e.g. cust_3f9a1c2b."""
    if not value or value == "unknown":
        return None
    key = _ref_key()
    digest = (hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest() if key
              else hashlib.sha256(f"{kind}:{value}".encode()).hexdigest())
    return f"{kind}_{digest[:10]}"


def severity_for(decision: str, risk_score: float, zombie_severity: Optional[str]) -> str:
    if decision == "BLOCK" and (risk_score >= 70 or zombie_severity == "CRITICAL"):
        return "critical"
    if decision == "BLOCK" or risk_score >= 70 or zombie_severity in ("CRITICAL", "HIGH"):
        return "high"
    if risk_score >= 30 or zombie_severity == "MEDIUM":
        return "medium"
    return "low"


class CaseStore:
    def __init__(self, db_url: str):
        self.engine, self.Session = engine_and_sessions(db_url, Base.metadata)

    # ── cases ──────────────────────────────────────────────────────────────────────────────
    def open_case(self, tenant_id: str, event_id: str, decision: str, snapshot: Dict[str, Any],
                  audit_id: Optional[str] = None, data_mode: Optional[str] = None) -> Optional[str]:
        now = time.time()
        sev = severity_for(decision, float(snapshot.get("risk_score") or 0),
                           (snapshot.get("zombie") or {}).get("severity"))
        case_id = f"case_{uuid.uuid4().hex[:12]}"
        with self.Session() as s:
            if s.query(CaseModel.id).filter_by(tenant_id=tenant_id, event_id=event_id).first():
                return None
            s.add(CaseModel(case_id=case_id, tenant_id=tenant_id, event_id=event_id, audit_id=audit_id,
                            decision=decision, severity=sev, status="open", data_mode=data_mode,
                            created_at=now, updated_at=now, snapshot=snapshot))
            s.add(CaseEventModel(case_id=case_id, tenant_id=tenant_id, ts=now, actor="policy-engine",
                                 kind="opened", detail={"decision": decision, "severity": sev,
                                                        "reason_codes": snapshot.get("reason_codes", [])}))
            s.commit()
        return case_id

    def get(self, tenant_id: str, case_id: str) -> Optional[dict]:
        with self.Session() as s:
            row = s.query(CaseModel).filter_by(tenant_id=tenant_id, case_id=case_id).one_or_none()
            return self._case_dict(row) if row else None

    def list(self, tenant_id: str, status: Optional[str] = None, severity: Optional[str] = None,
             limit: int = 50) -> List[dict]:
        with self.Session() as s:
            q = s.query(CaseModel).filter(CaseModel.tenant_id == tenant_id)
            if status:
                q = q.filter(CaseModel.status == status)
            if severity:
                q = q.filter(CaseModel.severity == severity)
            return [self._case_dict(r) for r in q.order_by(CaseModel.id.desc()).limit(limit).all()]

    def credential_cases(self, tenant_id: str, limit: int = 200) -> List[dict]:
        """Cases with a credential lifecycle signal, plus their recorded remediation decisions."""
        with self.Session() as s:
            rows = (s.query(CaseModel).filter(CaseModel.tenant_id == tenant_id).order_by(CaseModel.id.desc())
                    .limit(2000).all())
            cases = [self._case_dict(r) for r in rows if (r.snapshot or {}).get("zombie")][:limit]
            ids = [c["case_id"] for c in cases]
            events = (s.query(CaseEventModel).filter(CaseEventModel.tenant_id == tenant_id,
                                                     CaseEventModel.case_id.in_(ids),
                                                     CaseEventModel.kind.in_(("approved", "rejected")))
                      .order_by(CaseEventModel.id.asc()).all()) if ids else []
        history: Dict[str, List[dict]] = {}
        for e in events:
            history.setdefault(e.case_id, []).append({"ts": e.ts, "actor": e.actor, "kind": e.kind,
                                                       "action": (e.detail or {}).get("action")})
        out = []
        for c in cases:
            snap = c.pop("snapshot")
            z = snap.get("zombie") or {}
            out.append({**c, "token_ref": (snap.get("entities") or {}).get("token"), "lifecycle": z.get("lifecycle"),
                        "signals": z.get("signals", []), "zombie_severity": z.get("severity"),
                        "recommendation": z.get("recommendation"),
                        "reuse_count": (snap.get("observed") or {}).get("recent_reuse_count"),
                        "remediation": history.get(c["case_id"], [])})
        return out

    def counts(self, tenant_id: str) -> dict:
        with self.Session() as s:
            rows = s.query(CaseModel.status, CaseModel.severity, CaseModel.outcome).filter(
                CaseModel.tenant_id == tenant_id).all()
        out: dict = {"total": len(rows), "by_status": {}, "by_severity": {}, "by_outcome": {}}
        for status, sev, outcome in rows:
            out["by_status"][status] = out["by_status"].get(status, 0) + 1
            if status != "resolved":
                out["by_severity"][sev] = out["by_severity"].get(sev, 0) + 1
            if outcome:
                out["by_outcome"][outcome] = out["by_outcome"].get(outcome, 0) + 1
        return out

    def related(self, tenant_id: str, case_id: str, refs: Dict[str, Optional[str]], limit: int = 25) -> List[dict]:
        """Other cases of this tenant that share an entity reference (customer, token or IP block)."""
        wanted = {k: v for k, v in refs.items() if v}
        if not wanted:
            return []
        out = []
        with self.Session() as s:
            rows = (s.query(CaseModel).filter(CaseModel.tenant_id == tenant_id, CaseModel.case_id != case_id)
                    .order_by(CaseModel.id.desc()).limit(2000).all())
        for r in rows:
            entities = (r.snapshot or {}).get("entities") or {}
            shared = sorted(k for k, v in wanted.items() if entities.get(k) == v)
            if shared:
                out.append({**self._case_dict(r), "shared": shared})
            if len(out) >= limit:
                break
        return out

    def update(self, tenant_id: str, case_id: str, actor: str, kind: str, detail: dict, **fields) -> Optional[dict]:
        now = time.time()
        with self.Session() as s:
            row = s.query(CaseModel).filter_by(tenant_id=tenant_id, case_id=case_id).one_or_none()
            if row is None:
                return None
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = now
            s.add(CaseEventModel(case_id=case_id, tenant_id=tenant_id, ts=now, actor=actor, kind=kind, detail=detail))
            s.commit()
            return self._case_dict(row)

    def add_event(self, tenant_id: str, case_id: str, actor: str, kind: str, detail: dict) -> None:
        with self.Session() as s:
            s.add(CaseEventModel(case_id=case_id, tenant_id=tenant_id, ts=time.time(), actor=actor, kind=kind,
                                 detail=detail))
            s.commit()

    def timeline(self, tenant_id: str, case_id: str) -> List[dict]:
        with self.Session() as s:
            rows = (s.query(CaseEventModel).filter_by(tenant_id=tenant_id, case_id=case_id)
                    .order_by(CaseEventModel.id.asc()).all())
            return [{"ts": r.ts, "actor": r.actor, "kind": r.kind, "detail": r.detail} for r in rows]

    def resolved_outcomes(self, tenant_id: str) -> List[dict]:
        with self.Session() as s:
            rows = s.query(CaseModel).filter(CaseModel.tenant_id == tenant_id, CaseModel.status == "resolved").all()
            return [{"case_id": r.case_id, "outcome": r.outcome, "decision": r.decision,
                     "reason_codes": (r.snapshot or {}).get("reason_codes", [])} for r in rows]

    # ── agent runs ─────────────────────────────────────────────────────────────────────────
    def save_run(self, run: dict) -> None:
        with self.Session() as s:
            row = s.query(AgentRunModel).filter_by(run_id=run["run_id"]).one_or_none()
            if row is None:
                row = AgentRunModel(run_id=run["run_id"], case_id=run["case_id"], tenant_id=run["tenant_id"],
                                    status=run["status"], started_at=run["started_at"], trace=run["trace"])
                s.add(row)
            row.status = run["status"]
            row.finished_at = run.get("finished_at")
            row.trace = run["trace"]
            row.report = run.get("report")
            s.commit()

    def get_run(self, tenant_id: str, run_id: str) -> Optional[dict]:
        with self.Session() as s:
            row = s.query(AgentRunModel).filter_by(tenant_id=tenant_id, run_id=run_id).one_or_none()
            return self._run_dict(row) if row else None

    def runs(self, tenant_id: str, case_id: Optional[str] = None, limit: int = 20) -> List[dict]:
        with self.Session() as s:
            q = s.query(AgentRunModel).filter(AgentRunModel.tenant_id == tenant_id)
            if case_id:
                q = q.filter(AgentRunModel.case_id == case_id)
            return [self._run_dict(r) for r in q.order_by(AgentRunModel.id.desc()).limit(limit).all()]

    # ── internals ──────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _case_dict(r: CaseModel) -> dict:
        snap = r.snapshot or {}
        return {"case_id": r.case_id, "event_id": r.event_id, "audit_id": r.audit_id, "decision": r.decision,
                "severity": r.severity, "status": r.status, "outcome": r.outcome, "assignee": r.assignee,
                "data_mode": r.data_mode, "created_at": r.created_at, "updated_at": r.updated_at,
                "amount": snap.get("amount"), "currency": snap.get("currency"),
                "risk_score": snap.get("risk_score"), "reason_codes": snap.get("reason_codes", []),
                "headline": snap.get("headline"), "snapshot": snap}

    @staticmethod
    def _run_dict(r: AgentRunModel) -> dict:
        return {"run_id": r.run_id, "case_id": r.case_id, "status": r.status, "started_at": r.started_at,
                "finished_at": r.finished_at, "trace": r.trace, "report": r.report}


_stores: Dict[str, CaseStore] = {}
_lock = threading.Lock()


def case_db_url() -> str:
    explicit = os.getenv("NETVRIO_CASE_DB_URL", "").strip()
    if explicit:
        return explicit
    from backend.ingest.inbox import inbox_db_url

    return inbox_db_url()


def get_case_store() -> CaseStore:
    url = case_db_url()
    with _lock:
        store = _stores.get(url)
        if store is None:
            store = _stores[url] = CaseStore(url)
        return store

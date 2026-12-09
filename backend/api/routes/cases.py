"""Fraud case workspace and the bounded investigation agents (P2).

Analysts read and work cases; auditors may read. Every write is recorded on the case timeline with
the authenticated subject as the actor. Nothing here calls a payment gateway.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.agents.orchestrator import catalog, feedback_report, investigate
from backend.api.dependencies import require_roles
from backend.auth.principal import Principal, Role
from backend.cases.store import OUTCOMES, get_case_store
from backend.security.pii import pii_scrubber

router = APIRouter()
agents_router = APIRouter()

_reader = require_roles(Role.ANALYST, Role.AUDITOR)
_writer = require_roles(Role.ANALYST)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AssignBody(_Body):
    assignee: Optional[str] = Field(default=None, max_length=128)


class NoteBody(_Body):
    text: str = Field(min_length=1, max_length=2000)


class ApprovalBody(_Body):
    action: str = Field(min_length=1, max_length=64)
    approve: bool
    note: Optional[str] = Field(default=None, max_length=500)


class ResolveBody(_Body):
    outcome: Literal["confirmed_fraud", "legitimate", "disputed", "unknown"]
    note: Optional[str] = Field(default=None, max_length=1000)


def _case_or_404(tenant_id: str, case_id: str) -> dict:
    case = get_case_store().get(tenant_id, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="Case not found")  # 404, not 403: no enumeration
    return case


def _scrub(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    clean, _ = pii_scrubber.scrub(text)
    return clean


@router.get("")
def list_cases(status: Optional[Literal["open", "under_review", "resolved"]] = None,
               severity: Optional[Literal["critical", "high", "medium", "low"]] = None,
               limit: int = Query(default=50, ge=1, le=200), principal: Principal = Depends(_reader)):
    store = get_case_store()
    items = store.list(principal.tenant_id, status, severity, limit)
    for item in items:
        item.pop("snapshot", None)
    return {"items": items, "counts": store.counts(principal.tenant_id)}


@router.get("/{case_id}")
def get_case(case_id: str, principal: Principal = Depends(_reader)):
    store = get_case_store()
    case = _case_or_404(principal.tenant_id, case_id)
    entities = (case.get("snapshot") or {}).get("entities") or {}
    related = store.related(principal.tenant_id, case_id, entities, limit=10)
    for r in related:
        r.pop("snapshot", None)
    runs = store.runs(principal.tenant_id, case_id, limit=5)
    return {**case, "timeline": store.timeline(principal.tenant_id, case_id), "related": related,
            "latest_run": runs[0] if runs else None, "runs": [{k: r[k] for k in ("run_id", "status", "started_at")}
                                                              for r in runs]}


@router.post("/{case_id}/investigate")
def run_investigation(case_id: str, principal: Principal = Depends(_writer)):
    _case_or_404(principal.tenant_id, case_id)
    run = investigate(get_case_store(), principal.tenant_id, case_id, principal.subject)
    return run


@router.post("/{case_id}/assign")
def assign(case_id: str, body: AssignBody, principal: Principal = Depends(_writer)):
    case = _case_or_404(principal.tenant_id, case_id)
    if case["status"] == "resolved":
        raise HTTPException(status_code=409, detail="Case is resolved")
    assignee = body.assignee or principal.subject
    return get_case_store().update(principal.tenant_id, case_id, principal.subject, "assigned",
                                   {"assignee": assignee}, assignee=assignee,
                                   status="under_review" if case["status"] == "open" else case["status"])


@router.post("/{case_id}/notes")
def add_note(case_id: str, body: NoteBody, principal: Principal = Depends(_writer)):
    _case_or_404(principal.tenant_id, case_id)
    get_case_store().add_event(principal.tenant_id, case_id, principal.subject, "note", {"text": _scrub(body.text)})
    return {"ok": True}


@router.post("/{case_id}/approval")
def approval(case_id: str, body: ApprovalBody, principal: Principal = Depends(_writer)):
    """Record an analyst's decision on an agent recommendation. Recorded only; nothing is executed."""
    case = _case_or_404(principal.tenant_id, case_id)
    if case["status"] == "resolved":
        raise HTTPException(status_code=409, detail="Case is resolved")
    runs = get_case_store().runs(principal.tenant_id, case_id, limit=1)
    actions = (((runs[0].get("report") or {}).get("recommendation") or {}).get("actions") or []) if runs else []
    if body.action not in {a["action"] for a in actions}:
        raise HTTPException(status_code=422, detail="Action was not recommended by the latest investigation")
    get_case_store().add_event(principal.tenant_id, case_id, principal.subject,
                               "approved" if body.approve else "rejected",
                               {"action": body.action, "note": _scrub(body.note), "executed": False})
    return {"ok": True, "executed": False,
            "note": "Recorded on the case timeline. Netvrio does not call the gateway; act on it in your payment system."}


@router.post("/{case_id}/resolve")
def resolve(case_id: str, body: ResolveBody, principal: Principal = Depends(_writer)):
    case = _case_or_404(principal.tenant_id, case_id)
    if case["status"] == "resolved":
        raise HTTPException(status_code=409, detail="Case is already resolved")
    assert body.outcome in OUTCOMES
    return get_case_store().update(principal.tenant_id, case_id, principal.subject, "resolved",
                                   {"outcome": body.outcome, "note": _scrub(body.note)},
                                   status="resolved", outcome=body.outcome)


# ── agents ───────────────────────────────────────────────────────────────────────────────────

@agents_router.get("/credentials")
def credential_protection(principal: Principal = Depends(_reader)):
    """Credential lifecycle workspace: Zombie Card Saver cases and what was decided about them."""
    from backend.threat_intel.service import threat_intel

    items = get_case_store().credential_cases(principal.tenant_id)
    by_signal: dict = {}
    for i in items:
        for sig in i["signals"]:
            by_signal[sig] = by_signal.get(sig, 0) + 1
    return {"items": items, "by_signal": by_signal,
            "learned": threat_intel.store.learned_counts(principal.tenant_id),
            "enforcement": "Netvrio recommends; it does not revoke tokens at a gateway or issuer. "
                           "'Revoked tokens' are tokens Netvrio itself now refuses (local deny list)."}


@agents_router.get("/catalog")
def agent_catalog(principal: Principal = Depends(_reader)):
    return {"agents": catalog(),
            "control_plane": {"mode": "deterministic", "retries_per_agent": 1, "cancellation": "between agents",
                              "checkpoint": "after every agent", "gateway_access": "none",
                              "final_authority": "deterministic policy engine"}}


@agents_router.get("/runs")
def agent_runs(limit: int = Query(default=20, ge=1, le=100), principal: Principal = Depends(_reader)):
    runs = get_case_store().runs(principal.tenant_id, limit=limit)
    return {"items": [{"run_id": r["run_id"], "case_id": r["case_id"], "status": r["status"],
                       "started_at": r["started_at"], "finished_at": r["finished_at"],
                       "disposition": (r.get("report") or {}).get("disposition"),
                       "agents": [{"agent": t["agent"], "status": t["status"], "duration_ms": t.get("duration_ms")}
                                  for t in r["trace"]]} for r in runs]}


@agents_router.get("/runs/{run_id}")
def agent_run(run_id: str, principal: Principal = Depends(_reader)):
    run = get_case_store().get_run(principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@agents_router.get("/feedback")
def agent_feedback(principal: Principal = Depends(_reader)):
    return feedback_report(get_case_store(), principal.tenant_id)

import os
import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.api.data_mode import ALL_MODES, UNLABELLED
from backend.api.dependencies import require_roles
from backend.audit.audit_log import AuditRecordModel, SqlAuditRepository
from backend.auth.principal import Principal, Role
from backend.ingest.inbox import get_inbox
from backend.realtime.bus import event_bus

router = APIRouter()

_reader = require_roles(Role.ANALYST, Role.AUDITOR)


DataModeFilter = Literal["live_observed", "provider_test", "test_fixture", "unlabelled"]


def _mode_filter(query, data_mode: Optional[str]):
    if data_mode is None:
        return query
    mode_col = AuditRecordModel.record_payload["data_mode"].as_string()
    if data_mode == UNLABELLED:
        return query.filter(mode_col.is_(None))
    return query.filter(mode_col == data_mode)


def _audit_reader(principal: Principal = Depends(_reader)) -> str:
    return principal.tenant_id

db_url = os.environ.get("AUDIT_DB_URL", "sqlite:///netvrio_audit.db")
audit_repo = SqlAuditRepository(db_url)

DECISIONS = ("ALLOW", "REVIEW", "BLOCK", "QUARANTINE")


def _safe_summary(record: AuditRecordModel) -> dict:
    """Metadata-only projection of an audit record. Never returns the raw payload."""
    payload = record.record_payload or {}
    return {
        "audit_id": record.audit_id,
        "event_id": record.event_id,
        "merchant_id": record.merchant_id,
        "correlation_id": record.correlation_id,
        "timestamp": record.timestamp,
        "decision": payload.get("decision"),
        "risk_score": payload.get("risk_score"),
        "risk_level": payload.get("risk_level"),
        "zombie_detected": bool(payload.get("zombie_detected", False)),
        "reason_codes": list(payload.get("reason_codes") or []),
        "data_mode": payload.get("data_mode") or UNLABELLED,
        "missing_inputs": list(payload.get("missing_inputs") or []),
        "record_hash": record.current_hash,
    }


@router.get("")
def list_audit_records(
    limit: int = Query(default=25, ge=1, le=100),
    data_mode: Optional[DataModeFilter] = None,
    tenant_id: str = Depends(_audit_reader),
):
    """Most recent audit records for the calling tenant only, optionally for one data mode."""
    with audit_repo.Session() as session:
        rows = (
            _mode_filter(
                session.query(AuditRecordModel).filter_by(merchant_id=tenant_id, record_type="decision"),
                data_mode,
            )
            .order_by(AuditRecordModel.id.desc())
            .limit(limit)
            .all()
        )
        resolutions = _resolutions_for(session, tenant_id, [r.audit_id for r in rows])
        items = []
        for r in rows:
            item = _safe_summary(r)
            item["resolution"] = resolutions.get(r.audit_id)
            items.append(item)
        return {"items": items}


@router.get("/summary")
def audit_summary(data_mode: Optional[DataModeFilter] = None, tenant_id: str = Depends(_audit_reader)):
    """Aggregate decision counts for the calling tenant, computed in SQL (no full-table load).

    `by_mode` always splits the total by data mode. Pass `data_mode` to get the other figures for one
    mode only; without it they span every mode and `mixed_modes` says whether that mixes sources.
    """
    payload = AuditRecordModel.record_payload
    decision_col = payload["decision"].as_string()
    mode_col = payload["data_mode"].as_string()
    with audit_repo.Session() as session:
        tenant_rows = session.query(AuditRecordModel).filter(
            AuditRecordModel.merchant_id == tenant_id, AuditRecordModel.record_type == "decision"
        )
        by_mode = {m: 0 for m in (*ALL_MODES, UNLABELLED)}
        for mode, n in tenant_rows.with_entities(mode_col, func.count()).group_by(mode_col).all():
            by_mode[mode if mode in ALL_MODES else UNLABELLED] += n
        base = _mode_filter(tenant_rows, data_mode)
        counts = {d: 0 for d in DECISIONS}
        for decision, n in (
            base.with_entities(decision_col, func.count()).group_by(decision_col).all()
        ):
            if decision in counts:
                counts[decision] = n
        total = base.count()
        zombie = base.filter(payload["zombie_detected"].as_boolean().is_(True)).count()
        avg = base.with_entities(func.avg(payload["risk_score"].as_float())).scalar()
        return {
            "data_mode": data_mode or "all",
            "by_mode": by_mode,
            "mixed_modes": data_mode is None and sum(1 for n in by_mode.values() if n) > 1,
            "total": total,
            "decisions": counts,
            "zombie_detected": zombie,
            "average_risk_score": round(float(avg), 1) if avg is not None else None,
            "chain_verified": audit_repo.verify_chain_incremental(),
        }


@router.get("/inbox/quarantine")
def inbox_quarantine(limit: int = Query(default=50, ge=1, le=200), tenant_id: str = Depends(_audit_reader)):
    """Events whose id was reused with a different body. They were never processed; review them."""
    items = get_inbox().quarantined(tenant_id, limit)
    return {"items": items, "count": len(items)}


@router.get("/verify")
def audit_verify_full(tenant_id: str = Depends(_audit_reader)):
    """Full re-hash of the whole ledger (O(n)); catches out-of-band edits to old rows."""
    return {"chain_verified": audit_repo.verify_chain(), "scope": "full"}


@router.get("/{audit_id}")
def get_audit(audit_id: str, tenant_id: str = Depends(_audit_reader)):
    with audit_repo.Session() as session:
        # Enforce tenant ownership at query level
        record = session.query(AuditRecordModel).filter_by(audit_id=audit_id, merchant_id=tenant_id).first()
        if not record:
            raise HTTPException(status_code=404, detail="Audit not found or access denied")

        # Return only safe metadata
        safe_metadata = _safe_summary(record)
        safe_metadata["resolution"] = _resolutions_for(session, tenant_id, [audit_id]).get(audit_id)
        safe_metadata["chain_verified"] = audit_repo.verify_chain_incremental()
        return safe_metadata


# ── Analyst resolution of REVIEW decisions ──────────────────────────────────────────────────

class ResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["APPROVE", "DECLINE"]


def _resolution_id(audit_id: str) -> str:
    return f"res_{audit_id}"


def _resolutions_for(session, tenant_id: str, audit_ids: list) -> dict:
    if not audit_ids:
        return {}
    rows = (
        session.query(AuditRecordModel)
        .filter(
            AuditRecordModel.merchant_id == tenant_id,
            AuditRecordModel.record_type == "resolution",
            AuditRecordModel.audit_id.in_([_resolution_id(a) for a in audit_ids]),
        )
        .all()
    )
    return {
        r.record_payload.get("resolves"): {"action": r.record_payload.get("action"), "timestamp": r.timestamp}
        for r in rows
    }


@router.post("/{audit_id}/resolution")
def resolve_review(audit_id: str, body: ResolutionRequest, request: Request,
                   principal: Principal = Depends(require_roles(Role.ANALYST))):
    """Record an analyst's outcome for a REVIEW decision as its own hash-chained audit record."""
    tenant_id = principal.tenant_id
    with audit_repo.Session() as session:
        record = session.query(AuditRecordModel).filter_by(
            audit_id=audit_id, merchant_id=tenant_id, record_type="decision"
        ).first()
        if not record:
            raise HTTPException(status_code=404, detail="Audit not found or access denied")
        if (record.record_payload or {}).get("decision") != "REVIEW":
            raise HTTPException(status_code=409, detail="Only REVIEW decisions can be resolved")
        if _resolutions_for(session, tenant_id, [audit_id]):
            raise HTTPException(status_code=409, detail="Decision already resolved")
        event_id = record.event_id

    correlation_id = getattr(request.state, "correlation_id", "unknown")
    resolution = {
        "audit_id": _resolution_id(audit_id),
        "event_id": event_id,
        "merchant_id": tenant_id,
        "correlation_id": correlation_id,
        "timestamp": int(time.time()),
        "record_type": "resolution",
        "resolves": audit_id,
        "action": body.action,
        # The authenticated subject (JWT `sub`); "demo_user" only in test mode.
        "actor": principal.subject,
        "actor_auth": principal.auth_method,
    }
    try:
        record_hash = audit_repo.append_record(resolution)
    except IntegrityError:
        # Unique audit_id: a concurrent resolution won the race.
        raise HTTPException(status_code=409, detail="Decision already resolved") from None
    except (SQLAlchemyError, RuntimeError):
        # A failed write is not evidence that someone else resolved the case.
        raise HTTPException(status_code=503, detail="Unable to confirm resolution. Refresh and retry.") from None
    event_bus.publish(tenant_id, {
        "outcome": "RESOLVED", "source": "analyst", "event_id": event_id, "resolves": audit_id,
        "resolution": body.action, "correlation_id": correlation_id,
    })
    return {"audit_id": audit_id, "resolution": body.action, "record_hash": record_hash}

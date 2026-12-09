"""Durable event inbox (NRM-03): the source of truth for "has this event been decided?".

Every event that passes signature, schema and timestamp checks is claimed here before it is
processed. One row per (provider, environment, tenant, event_id), enforced by a UNIQUE constraint,
so two workers or two processes cannot both decide the same event.

  * Same key, same body digest, already decided   -> DUPLICATE (not processed again).
  * Same key, same digest, still processing        -> IN_FLIGHT, unless the lease has expired
                                                      (the worker died), then it is reclaimed.
  * Same key, same digest, last attempt failed     -> reclaimed for a retry (attempts + 1).
  * Same key, different body digest                -> QUARANTINED: recorded, never processed.

The digest is SHA-256 over the canonical JSON of the signed payload without its `timestamp`
(gateway adapters stamp receipt time, so a genuine retry differs only there). Only the digest is
stored, never the body, so the inbox holds no card or customer data.
"""
from __future__ import annotations

from dataclasses import dataclass
import enum
import hashlib
import json
import os
import threading
import time
from typing import Dict, List, Optional

from sqlalchemy import Column, Float, Integer, String, UniqueConstraint, create_engine, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.runtime_env import is_test_env

Base = declarative_base()

PROCESSING = "processing"
DECIDED = "decided"
FAILED = "failed"


class InboxEventModel(Base):
    __tablename__ = "event_inbox"
    __table_args__ = (
        UniqueConstraint("provider", "environment", "tenant_id", "event_id", name="ux_event_inbox_key"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(32), nullable=False)
    environment = Column(String(32), nullable=False)
    tenant_id = Column(String(128), nullable=False)
    event_id = Column(String(128), nullable=False)
    body_digest = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False)
    attempts = Column(Integer, nullable=False, default=1)
    first_seen = Column(Float, nullable=False)
    updated_at = Column(Float, nullable=False)
    last_error = Column(String(120), nullable=True)


class QuarantinedEventModel(Base):
    __tablename__ = "event_inbox_quarantine"
    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(32), nullable=False)
    environment = Column(String(32), nullable=False)
    tenant_id = Column(String(128), nullable=False, index=True)
    event_id = Column(String(128), nullable=False)
    stored_digest = Column(String(64), nullable=False)
    received_digest = Column(String(64), nullable=False)
    received_at = Column(Float, nullable=False)


class ClaimResult(str, enum.Enum):
    CLAIMED = "claimed"
    DUPLICATE = "duplicate"
    IN_FLIGHT = "in_flight"
    QUARANTINED = "quarantined"


@dataclass(frozen=True)
class InboxKey:
    provider: str
    environment: str
    tenant_id: str
    event_id: str


def body_digest(payload: dict) -> str:
    content = {k: v for k, v in payload.items() if k != "timestamp"}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def lease_seconds() -> float:
    try:
        value = float(os.getenv("NETVRIO_INBOX_LEASE_S", "300"))
    except ValueError:
        return 300.0
    return value if value > 0 else 300.0


class EventInbox:
    def __init__(self, db_url: str):
        kwargs: dict = {}
        if db_url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
            if db_url in ("sqlite://", "sqlite:///:memory:"):
                kwargs["poolclass"] = StaticPool
        self.engine = create_engine(db_url, **kwargs)
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)

    # ── claim / complete / release ─────────────────────────────────────────────────────────
    def claim(self, key: InboxKey, digest: str, now: Optional[float] = None) -> ClaimResult:
        now = time.time() if now is None else now
        with self.Session() as s:
            s.add(InboxEventModel(provider=key.provider, environment=key.environment, tenant_id=key.tenant_id,
                                  event_id=key.event_id, body_digest=digest, status=PROCESSING, attempts=1,
                                  first_seen=now, updated_at=now))
            try:
                s.commit()
                return ClaimResult.CLAIMED
            except IntegrityError:
                s.rollback()
            row = self._get(s, key)
            if row is None:  # deleted between insert and read; treat as a race and let the caller retry
                return ClaimResult.IN_FLIGHT
            if row.body_digest != digest:
                s.add(QuarantinedEventModel(provider=key.provider, environment=key.environment,
                                            tenant_id=key.tenant_id, event_id=key.event_id,
                                            stored_digest=row.body_digest, received_digest=digest, received_at=now))
                s.commit()
                return ClaimResult.QUARANTINED
            if row.status == DECIDED:
                return ClaimResult.DUPLICATE
            if row.status == PROCESSING and now - row.updated_at < lease_seconds():
                return ClaimResult.IN_FLIGHT
            # FAILED, or PROCESSING with an expired lease: compare-and-set so only one worker reclaims.
            res = s.execute(
                update(InboxEventModel)
                .where(InboxEventModel.id == row.id, InboxEventModel.status == row.status,
                       InboxEventModel.attempts == row.attempts)
                .values(status=PROCESSING, attempts=row.attempts + 1, updated_at=now, last_error=None)
            )
            s.commit()
            return ClaimResult.CLAIMED if res.rowcount == 1 else ClaimResult.IN_FLIGHT

    def complete(self, key: InboxKey) -> None:
        self._set_status(key, DECIDED, None)

    def release(self, key: InboxKey, error: str) -> None:
        self._set_status(key, FAILED, error[:120])

    # ── reads ──────────────────────────────────────────────────────────────────────────────
    def is_decided(self, key: InboxKey) -> bool:
        with self.Session() as s:
            row = self._get(s, key)
            return row is not None and row.status == DECIDED

    def status(self, key: InboxKey) -> Optional[dict]:
        with self.Session() as s:
            row = self._get(s, key)
            if row is None:
                return None
            return {"status": row.status, "attempts": row.attempts, "body_digest": row.body_digest,
                    "first_seen": row.first_seen, "updated_at": row.updated_at, "last_error": row.last_error}

    def quarantined(self, tenant_id: str, limit: int = 50) -> List[dict]:
        with self.Session() as s:
            rows = (s.query(QuarantinedEventModel).filter(QuarantinedEventModel.tenant_id == tenant_id)
                    .order_by(QuarantinedEventModel.id.desc()).limit(limit).all())
            return [{"provider": r.provider, "environment": r.environment, "event_id": r.event_id,
                     "stored_digest": r.stored_digest[:12], "received_digest": r.received_digest[:12],
                     "received_at": r.received_at} for r in rows]

    # ── internals ──────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _get(s, key: InboxKey) -> Optional[InboxEventModel]:
        return (s.query(InboxEventModel)
                .filter_by(provider=key.provider, environment=key.environment,
                           tenant_id=key.tenant_id, event_id=key.event_id)
                .one_or_none())

    def _set_status(self, key: InboxKey, status: str, error: Optional[str]) -> None:
        with self.Session() as s:
            s.execute(
                update(InboxEventModel)
                .where(InboxEventModel.provider == key.provider, InboxEventModel.environment == key.environment,
                       InboxEventModel.tenant_id == key.tenant_id, InboxEventModel.event_id == key.event_id)
                .values(status=status, last_error=error, updated_at=time.time())
            )
            s.commit()


_inboxes: Dict[str, EventInbox] = {}
_lock = threading.Lock()


def inbox_db_url() -> str:
    explicit = os.getenv("NETVRIO_INBOX_DB_URL", "").strip()
    if explicit:
        return explicit
    if is_test_env():
        return "sqlite://"  # per-process, like the old in-memory idempotency store
    return os.getenv("AUDIT_DB_URL", "sqlite:///netvrio_audit.db")


def get_inbox() -> EventInbox:
    url = inbox_db_url()
    with _lock:
        inbox = _inboxes.get(url)
        if inbox is None:
            inbox = EventInbox(url)
            _inboxes[url] = inbox
        return inbox

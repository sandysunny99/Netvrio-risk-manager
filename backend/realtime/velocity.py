"""Sliding-window behavioural counters computed from traffic the pipeline has actually accepted.

Replaces caller-supplied velocity with observed velocity: a customer's transactions in the last
hour, and how often a non-active (expired/replaced) card token was reused in the last 24 hours.
Keys are tenant-scoped; only opaque identifiers (customer ids, vault tokens) are used, and the SQL
store keeps only their SHA-256 digests.

Two backends (NETVRIO_VELOCITY_BACKEND):
  * memory: one process only. Fine for tests and a single worker.
  * sql:    shared by every worker and process that uses the same database, so counts do not
            split across workers. Default outside test mode. Uses NETVRIO_VELOCITY_DB_URL, then
            the event inbox's database.

Memory is bounded by evicting the least recently used keys, never by clearing every counter:
clearing all would let anyone reset everybody's velocity by sending many distinct customer ids.
"""
from __future__ import annotations

from collections import OrderedDict, deque
import hashlib
import os
import threading
import time
from typing import Deque, Dict, Optional, Protocol, Tuple

from sqlalchemy import Column, Float, Index, Integer, String, create_engine, delete, func, select
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.runtime_env import is_test_env

VELOCITY_WINDOW_S = 3600
REUSE_WINDOW_S = 86400
MAX_KEYS = 50_000


class Counter(Protocol):
    window: int

    def hit(self, tenant_id: str, key: str, now: Optional[float] = None) -> int: ...


class SlidingCounter:
    """In-process counter with least-recently-used eviction."""

    def __init__(self, window_seconds: int, max_keys: int = MAX_KEYS):
        self.window = window_seconds
        self.max_keys = max_keys
        self._events: "OrderedDict[Tuple[str, str], Deque[float]]" = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, tenant_id: str, key: str, now: Optional[float] = None) -> int:
        """Record one occurrence and return the count inside the window (including this one)."""
        now = time.time() if now is None else now
        k = (tenant_id, key)
        with self._lock:
            dq = self._events.get(k)
            if dq is None:
                while len(self._events) >= self.max_keys:
                    self._events.popitem(last=False)
                dq = self._events[k] = deque()
            else:
                self._events.move_to_end(k)
            dq.append(now)
            cutoff = now - self.window
            while dq and dq[0] < cutoff:
                dq.popleft()
            return len(dq)


Base = declarative_base()


class VelocityHitModel(Base):
    __tablename__ = "velocity_hits"
    __table_args__ = (Index("ix_velocity_hits_lookup", "counter", "tenant_id", "key_digest", "ts"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    counter = Column(String(32), nullable=False)
    tenant_id = Column(String(128), nullable=False)
    key_digest = Column(String(64), nullable=False)
    ts = Column(Float, nullable=False)


def _engine(db_url: str):
    kwargs: dict = {}
    if db_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if db_url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    engine = create_engine(db_url, **kwargs)
    Base.metadata.create_all(engine)
    return engine


class SqlSlidingCounter:
    """Shared counter: one row per hit, counted over the window, old rows pruned per key.

    Insert-then-count needs no lock: two workers hitting the same key at once each insert their
    row first, so each count includes the other's hit.
    """

    def __init__(self, name: str, window_seconds: int, engine):
        self.name = name
        self.window = window_seconds
        self.Session = sessionmaker(bind=engine)

    def hit(self, tenant_id: str, key: str, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        cutoff = now - self.window
        scope = (VelocityHitModel.counter == self.name, VelocityHitModel.tenant_id == tenant_id,
                 VelocityHitModel.key_digest == digest)
        with self.Session() as s:
            s.add(VelocityHitModel(counter=self.name, tenant_id=tenant_id, key_digest=digest, ts=now))
            s.execute(delete(VelocityHitModel).where(*scope, VelocityHitModel.ts < cutoff))
            s.commit()
            return int(s.execute(select(func.count()).where(*scope, VelocityHitModel.ts >= cutoff)).scalar_one())


class BehaviourTracker:
    def __init__(self, customer_velocity: Optional[Counter] = None, token_reuse: Optional[Counter] = None):
        self.customer_velocity = customer_velocity or SlidingCounter(VELOCITY_WINDOW_S)
        self.token_reuse = token_reuse or SlidingCounter(REUSE_WINDOW_S)

    @property
    def backend(self) -> str:
        return "sql" if isinstance(self.customer_velocity, SqlSlidingCounter) else "memory"

    def observe(self, tenant_id: str, customer_id: Optional[str], token: Optional[str], lifecycle: Optional[str]) -> dict:
        observed = {"velocity_1h": None, "recent_reuse_count": None}
        if customer_id and customer_id != "unknown":
            observed["velocity_1h"] = self.customer_velocity.hit(tenant_id, customer_id)
        if token and token != "unknown" and lifecycle in ("EXPIRED", "REPLACED"):
            # Uses of a dead credential; the first sighting is not yet a "reuse".
            observed["recent_reuse_count"] = self.token_reuse.hit(tenant_id, token) - 1
        return observed


def velocity_backend() -> str:
    value = os.getenv("NETVRIO_VELOCITY_BACKEND", "").strip().lower()
    if value in ("memory", "sql"):
        return value
    return "memory" if is_test_env() else "sql"


def velocity_db_url() -> str:
    explicit = os.getenv("NETVRIO_VELOCITY_DB_URL", "").strip()
    if explicit:
        return explicit
    from backend.ingest.inbox import inbox_db_url

    return inbox_db_url()


def build_tracker() -> BehaviourTracker:
    """A shared SQL-backed tracker."""
    engine = _engine(velocity_db_url())
    return BehaviourTracker(SqlSlidingCounter("customer_1h", VELOCITY_WINDOW_S, engine),
                            SqlSlidingCounter("token_reuse_24h", REUSE_WINDOW_S, engine))


# The single in-process tracker used by the memory backend.
behaviour_tracker = BehaviourTracker()
_trackers: Dict[str, BehaviourTracker] = {}
_lock = threading.Lock()


def get_behaviour_tracker() -> BehaviourTracker:
    """Chosen per call so the backend follows the environment (tests switch modes)."""
    if velocity_backend() == "memory":
        return behaviour_tracker
    key = velocity_backend() + "|" + (velocity_db_url() if velocity_backend() == "sql" else "")
    with _lock:
        tracker = _trackers.get(key)
        if tracker is None:
            tracker = _trackers[key] = build_tracker()
        return tracker


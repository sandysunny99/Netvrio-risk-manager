"""Velocity counters shared across workers (SQL) and bounded without a global reset (memory)."""
from sqlalchemy import select

from backend.realtime import velocity
from backend.realtime.velocity import (
    BehaviourTracker,
    SlidingCounter,
    SqlSlidingCounter,
    VelocityHitModel,
    _engine,
    get_behaviour_tracker,
    velocity_backend,
)


def test_memory_counter_evicts_least_recent_key_not_everything():
    c = SlidingCounter(3600, max_keys=3)
    for _ in range(5):
        c.hit("t", "victim", now=100)
    for i in range(10):  # attacker floods distinct ids
        c.hit("t", f"spam{i}", now=101)
        c.hit("t", "victim", now=101)  # victim stays recently used
    assert c.hit("t", "victim", now=102) == 16


def test_memory_counter_window():
    c = SlidingCounter(60)
    assert c.hit("t", "k", now=0) == 1
    assert c.hit("t", "k", now=30) == 2
    assert c.hit("t", "k", now=91) == 1


def test_sql_counter_counts_prunes_and_scopes():
    c = SqlSlidingCounter("customer_1h", 60, _engine("sqlite://"))
    assert c.hit("t1", "cust", now=0) == 1
    assert c.hit("t1", "cust", now=30) == 2
    assert c.hit("t2", "cust", now=30) == 1          # other tenant
    assert c.hit("t1", "other", now=30) == 1         # other key
    assert c.hit("t1", "cust", now=91) == 1          # rows before 31 pruned
    with c.Session() as s:
        rows = s.execute(select(VelocityHitModel.ts).where(VelocityHitModel.tenant_id == "t1",
                                                           VelocityHitModel.counter == "customer_1h")).all()
    assert sorted(r[0] for r in rows) == [30, 91]


def test_sql_counter_is_shared_between_workers(tmp_path):
    url = f"sqlite:///{tmp_path / 'v.db'}"
    worker_a = SqlSlidingCounter("customer_1h", 3600, _engine(url))
    worker_b = SqlSlidingCounter("customer_1h", 3600, _engine(url))
    assert worker_a.hit("t", "cust", now=10) == 1
    assert worker_b.hit("t", "cust", now=11) == 2
    assert worker_a.hit("t", "cust", now=12) == 3


def test_sql_store_keeps_only_digests():
    c = SqlSlidingCounter("customer_1h", 60, _engine("sqlite://"))
    c.hit("t", "cust_secret_123", now=0)
    with c.Session() as s:
        [digest] = s.execute(select(VelocityHitModel.key_digest)).scalars().all()
    assert "cust_secret_123" not in digest and len(digest) == 64


def test_tracker_observe_with_sql_backend():
    engine = _engine("sqlite://")
    tracker = BehaviourTracker(SqlSlidingCounter("customer_1h", 3600, engine),
                               SqlSlidingCounter("token_reuse_24h", 86400, engine))
    assert tracker.backend == "sql"
    assert tracker.observe("t", "c1", "tok", "EXPIRED") == {"velocity_1h": 1, "recent_reuse_count": 0}
    assert tracker.observe("t", "c1", "tok", "REPLACED") == {"velocity_1h": 2, "recent_reuse_count": 1}
    assert tracker.observe("t", "unknown", "tok", "ACTIVE") == {"velocity_1h": None, "recent_reuse_count": None}


def test_backend_selection(monkeypatch):
    monkeypatch.delenv("NETVRIO_VELOCITY_BACKEND", raising=False)
    assert velocity_backend() == "memory"                     # test mode
    assert get_behaviour_tracker() is velocity.behaviour_tracker
    monkeypatch.setenv("NETVRIO_ENV", "production")
    assert velocity_backend() == "sql"
    monkeypatch.setenv("NETVRIO_VELOCITY_BACKEND", "memory")
    assert velocity_backend() == "memory"
    monkeypatch.setenv("NETVRIO_VELOCITY_BACKEND", "sql")
    monkeypatch.setenv("NETVRIO_VELOCITY_DB_URL", "sqlite://")
    tracker = get_behaviour_tracker()
    assert tracker.backend == "sql" and get_behaviour_tracker() is tracker

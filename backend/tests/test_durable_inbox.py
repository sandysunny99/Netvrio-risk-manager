"""NRM-03: durable inbox with a unique (provider, environment, tenant, event_id) key and quarantine."""
import hashlib
import hmac
import json
import os
import threading
import time
import uuid

from fastapi.testclient import TestClient
import pytest

os.environ.setdefault("WEBHOOK_SECRET", "dummy_webhook_secret")

from backend.api.app import app  # noqa: E402
from backend.ingest.inbox import (  # noqa: E402
    ClaimResult,
    EventInbox,
    InboxKey,
    body_digest,
    lease_seconds,
)

client = TestClient(app)
KEY = InboxKey("api", "test_fixture", "t1", "evt_1")
D1, D2 = "a" * 64, "b" * 64


@pytest.fixture
def inbox():
    return EventInbox("sqlite://")


def test_first_claim_then_duplicate_after_decision(inbox):
    assert inbox.claim(KEY, D1) is ClaimResult.CLAIMED
    inbox.complete(KEY)
    assert inbox.is_decided(KEY)
    assert inbox.claim(KEY, D1) is ClaimResult.DUPLICATE


def test_conflicting_body_is_quarantined_and_original_kept(inbox):
    inbox.claim(KEY, D1)
    inbox.complete(KEY)
    assert inbox.claim(KEY, D2) is ClaimResult.QUARANTINED
    [q] = inbox.quarantined("t1")
    assert q["event_id"] == "evt_1" and q["stored_digest"] == D1[:12] and q["received_digest"] == D2[:12]
    assert inbox.status(KEY)["body_digest"] == D1 and inbox.status(KEY)["status"] == "decided"
    assert inbox.quarantined("t2") == []


def test_in_flight_until_lease_expires(inbox):
    now = time.time()
    assert inbox.claim(KEY, D1, now=now) is ClaimResult.CLAIMED
    assert inbox.claim(KEY, D1, now=now + 1) is ClaimResult.IN_FLIGHT
    assert inbox.claim(KEY, D1, now=now + lease_seconds() + 1) is ClaimResult.CLAIMED
    assert inbox.status(KEY)["attempts"] == 2


def test_failed_attempt_can_be_retried(inbox):
    inbox.claim(KEY, D1)
    inbox.release(KEY, "RuntimeError")
    assert inbox.status(KEY)["status"] == "failed" and inbox.status(KEY)["last_error"] == "RuntimeError"
    assert inbox.claim(KEY, D1) is ClaimResult.CLAIMED
    assert inbox.status(KEY)["attempts"] == 2 and inbox.status(KEY)["last_error"] is None


def test_key_is_scoped_by_provider_environment_and_tenant(inbox):
    for key in (KEY, InboxKey("razorpay", "test_fixture", "t1", "evt_1"),
                InboxKey("api", "live_observed", "t1", "evt_1"), InboxKey("api", "test_fixture", "t2", "evt_1")):
        assert inbox.claim(key, D1) is ClaimResult.CLAIMED


def test_digest_ignores_timestamp_but_not_content():
    base = {"event_id": "e", "merchant_id": "t", "timestamp": 1, "data": {"amount": 100}}
    assert body_digest(base) == body_digest({**base, "timestamp": 2})
    assert body_digest(base) == body_digest(dict(reversed(list(base.items()))))
    assert body_digest(base) != body_digest({**base, "data": {"amount": 101}})


def test_only_one_of_many_concurrent_claims_wins(tmp_path):
    url = f"sqlite:///{tmp_path / 'inbox.db'}"
    EventInbox(url)  # create tables once
    results, barrier = [], threading.Barrier(8)

    def worker():
        box = EventInbox(url)  # separate engine, like a separate worker process
        barrier.wait()
        results.append(box.claim(KEY, D1))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(ClaimResult.CLAIMED) == 1
    assert results.count(ClaimResult.IN_FLIGHT) == 7


def test_lease_env(monkeypatch):
    monkeypatch.setenv("NETVRIO_INBOX_LEASE_S", "30")
    assert lease_seconds() == 30
    for bad in ("0", "-1", "x"):
        monkeypatch.setenv("NETVRIO_INBOX_LEASE_S", bad)
        assert lease_seconds() == 300


# ── through the served webhook ─────────────────────────────────────────────────────────────

def _post(tenant: str, event_id: str, amount: int):
    payload = {"event_id": event_id, "merchant_id": tenant, "timestamp": int(time.time()),
               "data": {"amount": amount, "currency": "INR", "customer_id": "c1"}}
    body = json.dumps(payload).encode()
    sig = hmac.new(b"dummy_webhook_secret", body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/payment", content=body, headers={"x-signature": sig, "x-tenant-id": tenant})


def test_webhook_quarantines_reused_event_id_with_new_body():
    tenant, event_id = f"t_inbox_{uuid.uuid4().hex[:8]}", f"evt_{uuid.uuid4().hex[:12]}"
    assert _post(tenant, event_id, 500).status_code == 200
    assert _post(tenant, event_id, 500).status_code == 401           # exact retry: duplicate
    conflict = _post(tenant, event_id, 99_000)                       # same id, different amount
    assert conflict.status_code == 409 and "quarantined" in conflict.json()["detail"]

    listed = client.get("/audit/inbox/quarantine", headers={"x-tenant-id": tenant}).json()
    assert listed["count"] == 1 and listed["items"][0]["event_id"] == event_id
    other = client.get("/audit/inbox/quarantine", headers={"x-tenant-id": "t_someone_else"}).json()
    assert all(i["event_id"] != event_id for i in other["items"])

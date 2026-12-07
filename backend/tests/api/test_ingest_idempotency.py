"""N-02 / N-01: an event is claimed only once it is decided, and Razorpay dedup uses signed content."""
import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi.testclient import TestClient
import pytest

os.environ["WEBHOOK_SECRET"] = "dummy_webhook_secret"

from backend.api.app import app  # noqa: E402
from backend.api.routes import webhooks  # noqa: E402
from backend.realtime.bus import event_bus  # noqa: E402

client = TestClient(app, raise_server_exceptions=False)


def _signed_event(tenant: str) -> tuple[bytes, str]:
    body = json.dumps({
        "event_id": f"evt_{uuid.uuid4().hex[:12]}", "merchant_id": tenant, "timestamp": int(time.time()),
        "data": {"amount": 120.0, "currency": "INR"},
    }, separators=(",", ":")).encode()
    return body, hmac.new(b"dummy_webhook_secret", body, hashlib.sha256).hexdigest()


def test_failed_processing_releases_the_event_so_a_retry_is_decided(monkeypatch):
    tenant = f"t_idem_{uuid.uuid4().hex[:8]}"
    body, sig = _signed_event(tenant)
    headers = {"x-signature": sig, "x-tenant-id": tenant}

    def broken_append(_record):
        raise RuntimeError("audit store down")

    monkeypatch.setattr(webhooks.audit_repo, "append_record", broken_append)
    assert client.post("/webhooks/payment", content=body, headers=headers).status_code == 500

    monkeypatch.undo()
    retry = client.post("/webhooks/payment", content=body, headers=headers)
    assert retry.status_code == 200, retry.text
    assert retry.json()["decision"] in ("ALLOW", "REVIEW", "BLOCK", "QUARANTINE")
    # A decided event stays claimed: a third delivery is refused by the replay check.
    assert client.post("/webhooks/payment", content=body, headers=headers).status_code == 401


@pytest.fixture
def rzp(monkeypatch):
    tenant = f"t_rzp_{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "rzp_test_whsec")
    monkeypatch.setenv("RAZORPAY_TENANT_ID", tenant)
    return tenant


def test_razorpay_replay_with_a_new_event_id_header_is_a_duplicate(rzp):
    body = json.dumps({"entity": "event", "event": "payment.captured", "payload": {"payment": {"entity": {
        "id": f"pay_{uuid.uuid4().hex[:14]}", "amount": 49900, "currency": "INR", "status": "captured",
        "method": "card", "customer_id": "cust_test_1",
    }}}}).encode()
    sig = hmac.new(b"rzp_test_whsec", body, hashlib.sha256).hexdigest()

    first = client.post("/integrations/razorpay/webhook", content=body,
                        headers={"x-razorpay-signature": sig, "x-razorpay-event-id": "evt_a"})
    assert first.status_code == 200 and "decision" in first.json()
    # The header is not covered by the signature, so changing it must not re-open the event.
    replay = client.post("/integrations/razorpay/webhook", content=body,
                         headers={"x-razorpay-signature": sig, "x-razorpay-event-id": "evt_b"})
    assert replay.status_code == 200 and replay.json()["status"] == "duplicate"
    assert len([e for e in event_bus.recent(rzp, 10) if e.get("outcome") == "DECIDED"]) == 1


def test_razorpay_non_object_body_is_a_400_not_a_500(rzp):
    body = b"[1,2,3]"
    sig = hmac.new(b"rzp_test_whsec", body, hashlib.sha256).hexdigest()
    resp = client.post("/integrations/razorpay/webhook", content=body, headers={"x-razorpay-signature": sig})
    assert resp.status_code == 400

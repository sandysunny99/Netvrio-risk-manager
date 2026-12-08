"""Honeytokens: a planted decoy in a payment blocks it; a decoy-signed webhook is flagged."""
import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi.testclient import TestClient

os.environ["WEBHOOK_SECRET"] = "dummy_webhook_secret"

from backend.api.app import app  # noqa: E402
from backend.realtime.bus import event_bus  # noqa: E402
from backend.security.honeytokens import digest, matched_honeytoken, signed_with_honey_secret  # noqa: E402

client = TestClient(app)
DECOY_TOKEN = "tok_decoy_7f3a9c51e2"   # random string, not a real provider id
DECOY_CUSTOMER = "cust_decoy_b81d04"


def _send(tenant: str, secret: bytes = b"dummy_webhook_secret", token=None, customer="cust_real_1"):
    payload = {"event_id": f"evt_{uuid.uuid4().hex[:12]}", "merchant_id": tenant, "timestamp": int(time.time()),
               "data": {"amount": 120.0, "currency": "INR", "customer_id": customer}}
    if token:
        payload["token"] = token
    body = json.dumps(payload, separators=(",", ":")).encode()
    sig = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/payment", content=body, headers={"x-signature": sig, "x-tenant-id": tenant})


def _reasons(tenant: str, resp) -> list:
    audit = client.get(f"/audit/{resp.json()['audit_id']}", headers={"x-tenant-id": tenant}).json()
    return audit["reason_codes"]


def test_unconfigured_means_no_match(monkeypatch):
    monkeypatch.delenv("NETVRIO_HONEYTOKEN_HASHES", raising=False)
    assert matched_honeytoken([DECOY_TOKEN]) is None
    assert signed_with_honey_secret(b"{}", "00") is False


def test_payment_with_decoy_token_is_blocked_and_flagged(monkeypatch):
    monkeypatch.setenv("NETVRIO_HONEYTOKEN_HASHES", f"{digest(DECOY_TOKEN)},{digest(DECOY_CUSTOMER)}")
    tenant = f"t_honey_{uuid.uuid4().hex[:8]}"
    resp = _send(tenant, token=DECOY_TOKEN)
    assert resp.status_code == 200
    assert resp.json()["decision"] == "BLOCK"
    assert "HONEYTOKEN_TRIGGERED" in _reasons(tenant, resp)
    ev = event_bus.recent(tenant, 1)[-1]
    assert ev["honeytoken"] is True
    assert DECOY_TOKEN not in json.dumps(ev)  # the alert never echoes the decoy value


def test_decoy_customer_id_is_blocked(monkeypatch):
    monkeypatch.setenv("NETVRIO_HONEYTOKEN_HASHES", digest(DECOY_CUSTOMER))
    tenant = f"t_honey_{uuid.uuid4().hex[:8]}"
    resp = _send(tenant, customer=DECOY_CUSTOMER)
    assert resp.json()["decision"] == "BLOCK"


def test_ordinary_payment_is_not_affected(monkeypatch):
    monkeypatch.setenv("NETVRIO_HONEYTOKEN_HASHES", digest(DECOY_TOKEN))
    tenant = f"t_honey_{uuid.uuid4().hex[:8]}"
    resp = _send(tenant, token="tok_ordinary_1")
    assert resp.status_code == 200
    assert "HONEYTOKEN_TRIGGERED" not in _reasons(tenant, resp)
    assert event_bus.recent(tenant, 1)[-1]["honeytoken"] is False


def test_webhook_signed_with_decoy_secret_is_rejected_and_flagged(monkeypatch):
    monkeypatch.setenv("NETVRIO_HONEY_WEBHOOK_SECRETS", "decoy_secret_9b2e")
    tenant = f"t_honey_{uuid.uuid4().hex[:8]}"
    resp = _send(tenant, secret=b"decoy_secret_9b2e")
    assert resp.status_code == 401
    ev = event_bus.recent(tenant, 1)[-1]
    assert ev["outcome"] == "REJECTED" and ev["rejected_stage"] == "honeytoken"

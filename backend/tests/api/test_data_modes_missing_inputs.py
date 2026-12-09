"""NRM-01 data-mode labels and NRM-09 missing inputs treated as unknown."""
import hashlib
import hmac
import json
import os
import random
import time
import uuid

from fastapi.testclient import TestClient
import pytest

os.environ["WEBHOOK_SECRET"] = "dummy_webhook_secret"

from backend.api.app import app  # noqa: E402
from backend.api.data_mode import DataMode, resolve_data_mode  # noqa: E402
from backend.api.routes.webhooks import process_and_publish  # noqa: E402
from backend.realtime.bus import event_bus  # noqa: E402
from backend.realtime.generator import TrafficGenerator  # noqa: E402

client = TestClient(app)


def _tenant() -> str:
    return f"t_mode_{uuid.uuid4().hex[:8]}"


def _post(tenant: str, data: dict) -> dict:
    payload = {"event_id": f"evt_m_{uuid.uuid4().hex[:10]}", "merchant_id": tenant,
               "timestamp": int(time.time()), "data": data}
    body = json.dumps(payload).encode()
    sig = hmac.new(b"dummy_webhook_secret", body, hashlib.sha256).hexdigest()
    resp = client.post("/webhooks/payment", content=body, headers={"x-signature": sig, "x-tenant-id": tenant})
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- data modes -------------------------------------------------------------------------------

def test_mode_is_decided_by_server(monkeypatch):
    assert resolve_data_mode("generator") is DataMode.TEST_FIXTURE
    assert resolve_data_mode("api") is DataMode.TEST_FIXTURE  # NETVRIO_ENV=test in the suite
    monkeypatch.delenv("RAZORPAY_MODE", raising=False)
    assert resolve_data_mode("razorpay") is DataMode.PROVIDER_TEST  # default: never "live" by accident
    monkeypatch.setenv("RAZORPAY_MODE", "live")
    assert resolve_data_mode("razorpay") is DataMode.LIVE_OBSERVED
    monkeypatch.setenv("NETVRIO_ENV", "production")
    monkeypatch.delenv("NETVRIO_INGEST_DATA_MODE", raising=False)
    assert resolve_data_mode("api") is DataMode.LIVE_OBSERVED
    # The generator is synthetic in every environment.
    assert resolve_data_mode("generator") is DataMode.TEST_FIXTURE
    monkeypatch.setenv("NETVRIO_INGEST_DATA_MODE", "bogus")
    assert resolve_data_mode("api") is DataMode.TEST_FIXTURE


def test_payload_cannot_choose_its_mode():
    tenant = _tenant()
    payload = {"event_id": f"evt_{uuid.uuid4().hex[:8]}", "merchant_id": tenant, "timestamp": int(time.time()),
               "data": {"amount": 100}, "data_mode": "live_observed"}
    body = json.dumps(payload).encode()
    sig = hmac.new(b"dummy_webhook_secret", body, hashlib.sha256).hexdigest()
    resp = client.post("/webhooks/payment", content=body, headers={"x-signature": sig, "x-tenant-id": tenant})
    assert resp.status_code == 400  # extra fields are refused by the strict schema


def test_mode_is_on_response_feed_and_ledger():
    tenant = _tenant()
    res = _post(tenant, {"amount": 100, "customer_id": "c1"})
    assert res["data_mode"] == "test_fixture"
    assert event_bus.recent(tenant, 1)[-1]["data_mode"] == "test_fixture"
    item = client.get("/audit", headers={"x-tenant-id": tenant}).json()["items"][0]
    assert item["data_mode"] == "test_fixture"


def test_generator_events_are_test_fixtures():
    tenant = _tenant()
    gen = TrafficGenerator(tenant, lambda: "dummy_webhook_secret", process_and_publish, rng=random.Random(3))
    gen.config.attack_ratio = 0.0
    gen.emit_once()
    assert event_bus.recent(tenant, 1)[-1]["data_mode"] == "test_fixture"


def test_summary_splits_by_mode_and_filters(monkeypatch):
    tenant = _tenant()
    _post(tenant, {"amount": 100, "customer_id": "c1"})
    from backend.api.routes import webhooks
    real = webhooks.resolve_data_mode
    monkeypatch.setattr(webhooks, "resolve_data_mode", lambda source: DataMode.PROVIDER_TEST)
    _post(tenant, {"amount": 120000, "customer_id": "c2"})
    monkeypatch.setattr(webhooks, "resolve_data_mode", real)

    headers = {"x-tenant-id": tenant}
    all_modes = client.get("/audit/summary", headers=headers).json()
    assert all_modes["by_mode"]["test_fixture"] == 1
    assert all_modes["by_mode"]["provider_test"] == 1
    assert all_modes["by_mode"]["live_observed"] == 0
    assert all_modes["mixed_modes"] is True and all_modes["data_mode"] == "all"

    sandbox = client.get("/audit/summary", params={"data_mode": "provider_test"}, headers=headers).json()
    assert sandbox["total"] == 1 and sandbox["decisions"]["BLOCK"] == 1 and sandbox["mixed_modes"] is False
    live = client.get("/audit/summary", params={"data_mode": "live_observed"}, headers=headers).json()
    assert live["total"] == 0 and live["average_risk_score"] is None

    items = client.get("/audit", params={"data_mode": "provider_test"}, headers=headers).json()["items"]
    assert [i["data_mode"] for i in items] == ["provider_test"]
    assert client.get("/audit", params={"data_mode": "made_up"}, headers=headers).status_code == 422


# --- missing inputs ----------------------------------------------------------------------------

@pytest.mark.parametrize("data", [{}, {"amount": None}, {"amount": "100"}, {"amount": -5}, {"amount": True}])
def test_missing_or_invalid_amount_is_review_not_allow(data):
    res = _post(_tenant(), {**data, "customer_id": "c1"})
    assert res["decision"] == "REVIEW"
    assert "amount" in res["risk_assessment"]["missing_inputs"]
    assert res["risk_assessment"]["confidence"] < 1.0
    assert "insufficient_evidence" in [f["name"] for f in res["risk_assessment"]["risk_factors"]]


def test_missing_amount_is_recorded_in_the_ledger():
    tenant = _tenant()
    _post(tenant, {"customer_id": "c1"})
    item = client.get("/audit", headers={"x-tenant-id": tenant}).json()["items"][0]
    assert item["missing_inputs"] == ["amount"]
    assert "INSUFFICIENT_EVIDENCE" in item["reason_codes"]


def test_missing_customer_is_reported_but_not_forced_to_review():
    res = _post(_tenant(), {"amount": 100})
    assert res["decision"] == "ALLOW"
    assert res["risk_assessment"]["missing_inputs"] == ["customer_id"]


def test_complete_small_payment_is_still_allowed():
    res = _post(_tenant(), {"amount": 100, "customer_id": "c1"})
    assert res["decision"] == "ALLOW"
    assert res["risk_assessment"]["missing_inputs"] == []
    assert res["risk_assessment"]["confidence"] == 1.0


def test_missing_amount_never_relaxes_a_block():
    from backend.policy.engine import PolicyEngine
    from backend.policy.models import MerchantPolicy, SecurityValidationResult
    from backend.risk.models import RiskAssessment

    def decide(score, missing):
        ra = RiskAssessment(risk_level="HIGH", risk_score=score, confidence=0.5, risk_factors=[],
                            evidence_ids=["e"], correlation_id="c", timestamp=0, missing_inputs=missing)
        return PolicyEngine().evaluate(
            ra, MerchantPolicy(merchant_id="m", auto_block_threshold=90.0, auto_review_threshold=50.0,
                               require_step_up_for_zombie=True),
            SecurityValidationResult(is_valid_signature=True, is_idempotent=True, is_not_replayed=True,
                                     is_valid_tenant=True),
        ).decision
    assert decide(95.0, ["amount"]) == "BLOCK"
    assert decide(10.0, ["amount"]) == "REVIEW"
    assert decide(10.0, ["customer_id"]) == "ALLOW"


def test_customers_without_ids_do_not_share_a_velocity_window():
    tenant = _tenant()
    results = [_post(tenant, {"amount": 100}) for _ in range(8)]
    assert all("high_velocity" not in [f["name"] for f in r["risk_assessment"]["risk_factors"]] for r in results)

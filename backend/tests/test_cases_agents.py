"""P2: fraud cases and the bounded investigation agents."""
import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi.testclient import TestClient

os.environ.setdefault("WEBHOOK_SECRET", "dummy_webhook_secret")

from backend.agents import orchestrator  # noqa: E402
from backend.agents.orchestrator import SPECS, Finding, investigate  # noqa: E402
from backend.api.app import app  # noqa: E402
from backend.cases.store import CaseStore, pseudonym  # noqa: E402

client = TestClient(app)


def _post(tenant: str, data: dict, token: str | None = None) -> dict:
    payload = {"event_id": f"evt_{uuid.uuid4().hex[:12]}", "merchant_id": tenant, "timestamp": int(time.time()),
               "data": data}
    if token:
        payload["token"] = token
    body = json.dumps(payload).encode()
    sig = hmac.new(b"dummy_webhook_secret", body, hashlib.sha256).hexdigest()
    res = client.post("/webhooks/payment", content=body, headers={"x-signature": sig, "x-tenant-id": tenant})
    assert res.status_code == 200, res.text
    return res.json()


def _h(tenant: str) -> dict:
    return {"x-tenant-id": tenant}


def _tenant() -> str:
    return f"t_case_{uuid.uuid4().hex[:8]}"


def test_review_opens_case_allow_does_not():
    tenant = _tenant()
    allow = _post(tenant, {"amount": 50, "customer_id": "c1", "currency": "INR"})
    review = _post(tenant, {"amount": 25_000, "customer_id": "c1", "currency": "INR"})
    assert allow["decision"] == "ALLOW" and allow["case_id"] is None
    assert review["decision"] in ("REVIEW", "BLOCK") and review["case_id"]
    listed = client.get("/cases", headers=_h(tenant)).json()
    assert [c["case_id"] for c in listed["items"]] == [review["case_id"]]
    assert listed["counts"]["by_status"] == {"open": 1}


def test_case_snapshot_is_pseudonymized():
    tenant = _tenant()
    r = _post(tenant, {"amount": 25_000, "customer_id": "cust_real_42", "ip_address": "185.220.101.7",
                       "currency": "INR"}, token="tok_live_secret")
    case = client.get(f"/cases/{r['case_id']}", headers=_h(tenant)).json()
    blob = json.dumps(case)
    assert "cust_real_42" not in blob and "tok_live_secret" not in blob and "185.220.101.7" not in blob
    assert case["snapshot"]["entities"]["customer"] == pseudonym("customer", "cust_real_42")
    assert case["snapshot"]["entities"]["ip"] == "ip_185.220.101.0/24"


def test_case_is_tenant_isolated():
    tenant = _tenant()
    r = _post(tenant, {"amount": 25_000, "customer_id": "c1"})
    assert client.get(f"/cases/{r['case_id']}", headers=_h("t_other")).status_code == 404
    assert client.post(f"/cases/{r['case_id']}/investigate", headers=_h("t_other")).status_code == 404
    assert client.get("/cases", headers=_h("t_other_2")).json()["items"] == []


def test_investigation_runs_every_agent_with_trace_and_verified_findings():
    tenant = _tenant()
    r = _post(tenant, {"amount": 25_000, "customer_id": "c9", "card_lifecycle": "EXPIRED"}, token="tok_dead_9")
    run = client.post(f"/cases/{r['case_id']}/investigate", headers=_h(tenant)).json()
    assert run["status"] == "completed"
    assert [t["agent"] for t in run["trace"]] == [s.name for s in SPECS]
    assert all(t["status"] in ("completed", "abstained") for t in run["trace"])
    assert all(len(t["tool_calls"]) <= orchestrator.SPEC_BY_NAME[t["agent"]].max_steps for t in run["trace"])
    report = run["report"]
    evidence_ids = {e["id"] for e in report["evidence"]}
    assert report["findings"] and all(set(f["evidence_ids"]) <= evidence_ids for f in report["findings"])
    assert report["verification"]["rejected"] == 0
    assert report["disposition"] in ("likely_fraud", "suspicious", "insufficient_evidence", "likely_legitimate")
    assert all(a["action"] != "revoke_token" for a in report["recommendation"]["actions"])
    case = client.get(f"/cases/{r['case_id']}", headers=_h(tenant)).json()
    assert case["status"] == "under_review" and case["latest_run"]["run_id"] == run["run_id"]
    kinds = [e["kind"] for e in case["timeline"]]
    assert kinds[:1] == ["opened"] and "investigation_finished" in kinds


def test_related_cases_feed_the_network_agent():
    tenant = _tenant()
    first = _post(tenant, {"amount": 25_000, "customer_id": "shared_cust"})
    second = _post(tenant, {"amount": 30_000, "customer_id": "shared_cust"})
    run = client.post(f"/cases/{second['case_id']}/investigate", headers=_h(tenant)).json()
    related = [e for e in run["report"]["evidence"] if e["kind"] == "related_case"]
    assert [e["data"]["case_id"] for e in related] == [first["case_id"]]
    graph = run["report"]["graph"]
    assert any(e["basis"] == "observed" and e["source"] == first["case_id"] for e in graph["edges"])


def test_verifier_rejects_fabricated_and_cross_tenant_evidence(monkeypatch):
    store = CaseStore("sqlite://")
    cid = store.open_case("tA", "e1", "REVIEW", {"risk_score": 40, "reason_codes": ["X"],
                                                 "risk_factors": [{"name": "f", "description": "d", "score_impact": 40}],
                                                 "entities": {}})
    original = orchestrator.RUNNERS["transaction_risk"]

    def lying_agent(state, tools):
        out = original(state, tools)
        out["findings"].append(Finding("Made-up claim", "strong", ["ev_does_not_exist"]))
        out["findings"].append(Finding("Uncited claim", "strong", []))
        return out

    monkeypatch.setitem(orchestrator.RUNNERS, "transaction_risk", lying_agent)
    run = investigate(store, "tA", cid, "tester")
    ver = run["report"]["verification"]
    assert ver["rejected"] == 2 and ver["status"] == "partially_verified"
    claims = [f["claim"] for f in run["report"]["findings"]]
    assert "Made-up claim" not in claims and "Uncited claim" not in claims


def test_agent_failure_is_recorded_and_retried_once(monkeypatch):
    store = CaseStore("sqlite://")
    cid = store.open_case("tA", "e2", "REVIEW", {"risk_score": 40, "entities": {}})
    calls = {"n": 0}

    def flaky(state, tools):
        calls["n"] += 1
        raise RuntimeError("boom")

    monkeypatch.setitem(orchestrator.RUNNERS, "threat_intel", flaky)
    run = investigate(store, "tA", cid, "tester")
    entry = next(t for t in run["trace"] if t["agent"] == "threat_intel")
    assert entry["status"] == "failed" and entry["attempts"] == 2 and calls["n"] == 2
    assert run["status"] == "failed"
    assert next(t for t in run["trace"] if t["agent"] == "investigation")["status"] == "failed"  # dependency


def test_tool_allow_list_and_step_budget(monkeypatch):
    store = CaseStore("sqlite://")
    cid = store.open_case("tA", "e3", "REVIEW", {"risk_score": 40, "entities": {}})

    def greedy(state, tools):
        for _ in range(10):
            tools.call("get_evidence")
        return {"findings": []}

    def sneaky(state, tools):
        tools.call("get_case_snapshot")  # not in this agent's allow-list
        return {"findings": []}

    monkeypatch.setitem(orchestrator.RUNNERS, "behavioural", greedy)
    monkeypatch.setitem(orchestrator.RUNNERS, "threat_intel", sneaky)
    run = investigate(store, "tA", cid, "tester")
    by = {t["agent"]: t for t in run["trace"]}
    assert by["behavioural"]["status"] == "failed" and "BudgetExceeded" in by["behavioural"]["error"]
    assert by["threat_intel"]["status"] == "failed" and "ToolNotPermitted" in by["threat_intel"]["error"]


def test_analyst_workflow_and_approval_only_for_recommended_actions():
    tenant = _tenant()
    r = _post(tenant, {"amount": 25_000, "customer_id": "c5"})
    cid = r["case_id"]
    assert client.post(f"/cases/{cid}/assign", json={}, headers=_h(tenant)).json()["assignee"]
    assert client.post(f"/cases/{cid}/notes", json={"text": "Called customer at 9876543210"},
                       headers=_h(tenant)).status_code == 200
    assert client.post(f"/cases/{cid}/approval", json={"action": "approve_payment", "approve": True},
                       headers=_h(tenant)).status_code == 422  # no investigation yet
    run = client.post(f"/cases/{cid}/investigate", headers=_h(tenant)).json()
    action = run["report"]["recommendation"]["actions"][0]["action"]
    ok = client.post(f"/cases/{cid}/approval", json={"action": action, "approve": True}, headers=_h(tenant)).json()
    assert ok["executed"] is False
    res = client.post(f"/cases/{cid}/resolve", json={"outcome": "legitimate"}, headers=_h(tenant)).json()
    assert res["status"] == "resolved" and res["outcome"] == "legitimate"
    assert client.post(f"/cases/{cid}/resolve", json={"outcome": "legitimate"}, headers=_h(tenant)).status_code == 409
    timeline = client.get(f"/cases/{cid}", headers=_h(tenant)).json()["timeline"]
    note = next(e for e in timeline if e["kind"] == "note")
    assert "9876543210" not in note["detail"]["text"]
    assert [e["kind"] for e in timeline][-1] == "resolved"


def test_catalog_runs_and_feedback_endpoints():
    tenant = _tenant()
    cat = client.get("/agents/catalog", headers=_h(tenant)).json()
    assert {a["name"] for a in cat["agents"]} >= {s.name for s in SPECS} | {"feedback"}
    assert cat["control_plane"]["gateway_access"] == "none"
    r = _post(tenant, {"amount": 25_000, "customer_id": "c7"})
    run = client.post(f"/cases/{r['case_id']}/investigate", headers=_h(tenant)).json()
    runs = client.get("/agents/runs", headers=_h(tenant)).json()["items"]
    assert runs[0]["run_id"] == run["run_id"]
    assert client.get(f"/agents/runs/{run['run_id']}", headers=_h("t_other")).status_code == 404
    fb = client.get("/agents/feedback", headers=_h(tenant)).json()
    assert fb["proposals"] == [] and "Proposals only" in fb["note"]


def test_feedback_proposes_review_for_noisy_rule():
    store = CaseStore("sqlite://")
    for i in range(6):
        cid = store.open_case("tF", f"e{i}", "REVIEW", {"risk_score": 30, "reason_codes": ["HIGH_AMOUNT"], "entities": {}})
        store.update("tF", cid, "analyst", "resolved", {}, status="resolved", outcome="legitimate")
    report = orchestrator.feedback_report(store, "tF")
    assert report["proposals"][0]["reason_code"] == "HIGH_AMOUNT"
    assert "approval" in report["proposals"][0]["requires"]


def test_single_signal_is_not_called_fraud():
    store = CaseStore("sqlite://")
    cid = store.open_case("tC", "e1", "REVIEW", {"risk_score": 40, "reason_codes": ["HIGH_AMOUNT"], "entities": {},
                                                 "risk_factors": [{"name": "high_amount", "description": "Amount > 10k",
                                                                   "score_impact": 40}]})
    report = investigate(store, "tC", cid, "tester")["report"]
    assert report["disposition"] == "insufficient_evidence" and report["abstained"] is True
    assert report["recommendation"]["actions"][0]["action"] == "request_step_up"


def test_corroborated_signals_are_likely_fraud():
    store = CaseStore("sqlite://")
    cid = store.open_case("tC", "e2", "BLOCK", {
        "risk_score": 90, "entities": {},
        "risk_factors": [{"name": "high_amount", "description": "Amount > 10k", "score_impact": 40}],
        "zombie": {"signals": ["COMPROMISED_SOURCE"], "severity": "CRITICAL", "lifecycle": "ACTIVE"},
        "threat_matches": [{"source": "spamhaus", "category": "hijacked_netblock", "confidence": 0.95, "stale": False}]})
    report = investigate(store, "tC", cid, "tester")["report"]
    assert report["disposition"] == "likely_fraud" and report["confidence"] == "high"
    assert {a["action"] for a in report["recommendation"]["actions"]} == {"keep_blocked", "recommend_token_revocation"}


def test_credential_protection_lists_zombie_cases_with_remediation():
    tenant = _tenant()
    r = _post(tenant, {"amount": 900, "customer_id": "cz", "card_lifecycle": "EXPIRED"}, token="tok_dead_z")
    _post(tenant, {"amount": 25_000, "customer_id": "cq"})  # amount-only case, no credential signal
    assert r["case_id"]
    run = client.post(f"/cases/{r['case_id']}/investigate", headers=_h(tenant)).json()
    action = run["report"]["recommendation"]["actions"][0]["action"]
    client.post(f"/cases/{r['case_id']}/approval", json={"action": action, "approve": True}, headers=_h(tenant))
    data = client.get("/agents/credentials", headers=_h(tenant)).json()
    assert [i["case_id"] for i in data["items"]] == [r["case_id"]]
    item = data["items"][0]
    assert item["lifecycle"] == "EXPIRED" and item["token_ref"].startswith("token_") and "tok_dead_z" not in json.dumps(data)
    assert item["remediation"][0]["action"] == action and "does not revoke" in data["enforcement"]

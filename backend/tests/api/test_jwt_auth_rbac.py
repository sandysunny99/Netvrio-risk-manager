"""Production authentication: JWT validation, tenant binding from claims, roles, stream tickets."""
import hashlib
import hmac
import json
import time
import uuid

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
import pytest

from backend.api.app import app
from backend.auth import jwt_validator, stream_tickets

client = TestClient(app)

SECRET = "s" * 48
ISS = "https://idp.test/realms/netvrio"
AUD = "netvrio-api"
WEBHOOK_SECRET = "prod_webhook_secret_for_tests"


@pytest.fixture(autouse=True)
def production_jwt(monkeypatch):
    monkeypatch.setenv("NETVRIO_ENV", "production")
    monkeypatch.setenv("NETVRIO_TENANT_AUTH_MODE", "JWT")
    monkeypatch.setenv("NETVRIO_JWT_ISSUER", ISS)
    monkeypatch.setenv("NETVRIO_JWT_AUDIENCE", AUD)
    monkeypatch.setenv("NETVRIO_JWT_HS256_SECRET", SECRET)
    monkeypatch.delenv("NETVRIO_JWT_JWKS_URL", raising=False)
    monkeypatch.setenv("WEBHOOK_SECRET", WEBHOOK_SECRET)
    # Production requires Redis for idempotency; these tests are about auth, so use the in-memory store.
    from backend.api.routes import gateway_common, webhooks
    from backend.security import idempotency, replay
    for module in (gateway_common, webhooks, replay):
        monkeypatch.setattr(module, "get_idempotency_store", lambda: idempotency._in_memory_store)


def token(tenant="t_jwt_a", roles=("analyst",), key=SECRET, alg="HS256", **overrides) -> str:
    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "sub": "user-42", "iat": now, "exp": now + 300,
              "tenant_id": tenant, "roles": list(roles)}
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)


def bearer(tok: str) -> dict:
    return {"authorization": f"Bearer {tok}"}


def post_payment(tenant: str, roles=("ingest",)):
    payload = {"event_id": f"evt_jwt_{uuid.uuid4().hex[:10]}", "merchant_id": tenant,
               "timestamp": int(time.time()), "data": {"amount": 100}}
    body = json.dumps(payload).encode()
    sig = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/payment", content=body,
                       headers={"x-signature": sig, **bearer(token(tenant, roles))})


def test_valid_token_reads_its_own_tenant():
    resp = client.get("/audit/summary", headers=bearer(token()))
    assert resp.status_code == 200


def test_missing_token_is_401():
    assert client.get("/audit/summary").status_code == 401


def test_tenant_header_is_ignored_in_production():
    resp = client.get("/audit/summary", headers={"x-tenant-id": "t_jwt_a"})
    assert resp.status_code == 401


@pytest.mark.parametrize("bad", [
    {"aud": "someone-else"},
    {"iss": "https://evil.example"},
    {"exp": int(time.time()) - 3600},
    {"exp": None},
    {"sub": None},
])
def test_invalid_claims_are_rejected(bad):
    assert client.get("/audit/summary", headers=bearer(token(**bad))).status_code == 401


def test_wrong_signature_is_rejected():
    assert client.get("/audit/summary", headers=bearer(token(key="x" * 48))).status_code == 401


def test_alg_none_is_rejected():
    now = int(time.time())
    unsigned = jwt.encode({"iss": ISS, "aud": AUD, "sub": "u", "iat": now, "exp": now + 60,
                           "tenant_id": "t", "roles": ["admin"]}, None, algorithm="none")
    assert client.get("/audit/summary", headers=bearer(unsigned)).status_code == 401


def test_token_without_tenant_claim_is_403():
    assert client.get("/audit/summary", headers=bearer(token(tenant=None))).status_code == 403


def test_unconfigured_production_fails_closed(monkeypatch):
    monkeypatch.delenv("NETVRIO_JWT_HS256_SECRET")
    resp = client.get("/audit/summary", headers=bearer(token()))
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Authentication not configured"


def test_short_shared_secret_is_refused(monkeypatch):
    monkeypatch.setenv("NETVRIO_JWT_HS256_SECRET", "short")
    assert client.get("/audit/summary", headers=bearer(token(key="short"))).status_code == 503


def test_role_is_enforced_per_route():
    # An analyst cannot post payment events; an ingest client cannot read the ledger.
    assert post_payment("t_jwt_roles", roles=("analyst",)).status_code == 403
    assert client.get("/audit/summary", headers=bearer(token(roles=("ingest",)))).status_code == 403
    # Unknown roles grant nothing.
    assert client.get("/audit/summary", headers=bearer(token(roles=("superuser",)))).status_code == 403


def test_tenant_comes_from_token_not_payload():
    tenant_a = f"t_jwt_a_{uuid.uuid4().hex[:6]}"
    tenant_b = f"t_jwt_b_{uuid.uuid4().hex[:6]}"
    assert post_payment(tenant_a).status_code == 200

    items_a = client.get("/audit", headers=bearer(token(tenant_a))).json()["items"]
    items_b = client.get("/audit", headers=bearer(token(tenant_b))).json()["items"]
    assert len(items_a) == 1
    assert items_b == []

    # A token for tenant B cannot post an event whose payload claims tenant A.
    payload = {"event_id": f"evt_x_{uuid.uuid4().hex[:8]}", "merchant_id": tenant_a,
               "timestamp": int(time.time()), "data": {"amount": 100}}
    body = json.dumps(payload).encode()
    sig = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    resp = client.post("/webhooks/payment", content=body,
                       headers={"x-signature": sig, **bearer(token(tenant_b, ("ingest",)))})
    assert resp.status_code == 403


def test_resolution_records_the_authenticated_subject():
    tenant = f"t_jwt_res_{uuid.uuid4().hex[:6]}"
    payload = {"event_id": f"evt_r_{uuid.uuid4().hex[:8]}", "merchant_id": tenant, "timestamp": int(time.time()),
               "data": {"amount": 100, "card_lifecycle": "EXPIRED", "recent_reuse_count": 6}}
    body = json.dumps(payload).encode()
    sig = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    res = client.post("/webhooks/payment", content=body, headers={"x-signature": sig, **bearer(token(tenant, ("ingest",)))})
    assert res.status_code == 200 and res.json()["decision"] == "REVIEW"
    audit_id = res.json()["audit_id"]

    # An auditor may read but not resolve.
    denied = client.post(f"/audit/{audit_id}/resolution", json={"action": "APPROVE"},
                         headers=bearer(token(tenant, ("auditor",))))
    assert denied.status_code == 403
    ok = client.post(f"/audit/{audit_id}/resolution", json={"action": "APPROVE"},
                     headers=bearer(token(tenant, ("analyst",), sub="analyst-7")))
    assert ok.status_code == 200

    from backend.api.routes.audit import audit_repo
    from backend.audit.audit_log import AuditRecordModel
    with audit_repo.Session() as session:
        rec = session.query(AuditRecordModel).filter_by(merchant_id=tenant, record_type="resolution").one()
        assert rec.record_payload["actor"] == "analyst-7"
        assert rec.record_payload["actor_auth"] == "jwt"


def test_stream_ticket_flow():
    resp = client.post("/live/stream-ticket", headers=bearer(token("t_jwt_stream")))
    assert resp.status_code == 200
    ticket = resp.json()["ticket"]
    assert resp.json()["expires_in"] == stream_tickets.TICKET_TTL_SECONDS
    assert client.get("/live/snapshot", params={"ticket": ticket}).status_code == 200
    # Production ignores the demo ?tenant= fallback.
    assert client.get("/live/snapshot", params={"tenant": "t_jwt_stream"}).status_code == 401
    # A ticket is not a bearer token for other routes.
    assert client.get("/audit/summary", headers=bearer(ticket)).status_code == 401


def test_stream_ticket_expiry_and_tamper(monkeypatch):
    ticket = client.post("/live/stream-ticket", headers=bearer(token())).json()["ticket"]
    tampered = ticket[:-2] + ("AA" if not ticket.endswith("AA") else "BB")
    assert client.get("/live/snapshot", params={"ticket": tampered}).status_code == 401
    # Issue a ticket as if it were minted two TTLs ago.
    real_time = time.time
    monkeypatch.setattr(stream_tickets.time, "time", lambda: real_time() - 2 * stream_tickets.TICKET_TTL_SECONDS)
    old = client.post("/live/stream-ticket", headers=bearer(token())).json()["ticket"]
    monkeypatch.setattr(stream_tickets.time, "time", real_time)
    assert client.get("/live/snapshot", params={"ticket": old}).status_code == 401


def test_ingest_role_cannot_get_a_stream_ticket():
    assert client.post("/live/stream-ticket", headers=bearer(token(roles=("ingest",)))).status_code == 403


def test_operator_controls_need_admin(monkeypatch):
    monkeypatch.setenv("NETVRIO_ENV", "staging")
    monkeypatch.setenv("NETVRIO_DEMO_MODE", "true")
    assert client.get("/live/generator", headers=bearer(token(roles=("analyst",)))).status_code == 403
    assert client.get("/live/generator", headers=bearer(token(roles=("admin",)))).status_code == 200


def test_oidc_jwks_rs256_with_keycloak_role_path(monkeypatch):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class FakeJWKS:
        def get_signing_key_from_jwt(self, _tok):
            return type("K", (), {"key": private.public_key()})()

    monkeypatch.delenv("NETVRIO_JWT_HS256_SECRET")
    monkeypatch.setenv("NETVRIO_JWT_JWKS_URL", "https://idp.test/realms/netvrio/protocol/openid-connect/certs")
    monkeypatch.setenv("NETVRIO_JWT_ROLES_CLAIM", "realm_access.roles")
    monkeypatch.setattr(jwt_validator, "_jwks_client", lambda _url: FakeJWKS())

    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "sub": "kc-user", "iat": now, "exp": now + 60,
              "tenant_id": "t_kc", "realm_access": {"roles": ["auditor", "offline_access"]}}
    rs = jwt.encode(claims, private, algorithm="RS256")
    assert client.get("/audit/summary", headers=bearer(rs)).status_code == 200
    # An HS256 token signed with the public key bytes (algorithm confusion) is refused.
    assert client.get("/audit/summary", headers=bearer(token(key=SECRET))).status_code == 401


def test_jwks_url_must_be_https(monkeypatch):
    monkeypatch.delenv("NETVRIO_JWT_HS256_SECRET")
    monkeypatch.setenv("NETVRIO_JWT_JWKS_URL", "http://idp.test/certs")
    assert client.get("/audit/summary", headers=bearer(token())).status_code == 503


def test_gateway_tenant_binding_fails_closed_in_production(monkeypatch):
    from fastapi import HTTPException

    from backend.api.routes.gateway_common import gateway_tenant, tenant_for_status
    monkeypatch.delenv("RAZORPAY_TENANT_ID", raising=False)
    with pytest.raises(HTTPException) as exc:
        gateway_tenant("RAZORPAY_TENANT_ID")
    assert exc.value.status_code == 503
    monkeypatch.setenv("RAZORPAY_TENANT_ID", "t_rzp")
    assert gateway_tenant("RAZORPAY_TENANT_ID") == "t_rzp"
    assert tenant_for_status("RAZORPAY_TENANT_ID") is None  # not revealed unauthenticated

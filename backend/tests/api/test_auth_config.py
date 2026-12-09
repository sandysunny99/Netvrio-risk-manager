"""Public console sign-in configuration and the CSP that lets the console reach the IdP."""
from fastapi.testclient import TestClient

from backend.api.app import app

client = TestClient(app)
ISS = "https://idp.test/realms/netvrio"


def test_test_mode_uses_demo_header():
    assert client.get("/auth/config").json() == {"mode": "test_header"}


def test_production_without_client_id_is_unconfigured(monkeypatch):
    monkeypatch.setenv("NETVRIO_ENV", "production")
    monkeypatch.setenv("NETVRIO_JWT_ISSUER", ISS)
    monkeypatch.delenv("NETVRIO_OIDC_CLIENT_ID", raising=False)
    assert client.get("/auth/config").json() == {"mode": "unconfigured"}


def test_production_oidc_config_has_no_secrets(monkeypatch):
    monkeypatch.setenv("NETVRIO_ENV", "production")
    monkeypatch.setenv("NETVRIO_JWT_ISSUER", ISS + "/")
    monkeypatch.setenv("NETVRIO_OIDC_CLIENT_ID", "netvrio-console")
    monkeypatch.setenv("NETVRIO_JWT_HS256_SECRET", "s" * 48)
    body = client.get("/auth/config").json()
    assert body == {"mode": "oidc", "issuer": ISS, "client_id": "netvrio-console", "scope": "openid profile"}
    assert "s" * 48 not in str(body)


def test_csp_allows_only_the_issuer_origin(monkeypatch):
    monkeypatch.delenv("NETVRIO_JWT_ISSUER", raising=False)
    assert "connect-src 'self';" in client.get("/health").headers["content-security-policy"]
    monkeypatch.setenv("NETVRIO_JWT_ISSUER", ISS)
    assert "connect-src 'self' https://idp.test;" in client.get("/health").headers["content-security-policy"]
    monkeypatch.setenv("NETVRIO_JWT_ISSUER", "http://plain.test")
    assert "connect-src 'self';" in client.get("/health").headers["content-security-policy"]

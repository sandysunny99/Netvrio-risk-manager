"""Render must not route users to a console with incomplete production sign-in."""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.api.app import app

client = TestClient(app)
SETTINGS = {
    "NETVRIO_JWT_ISSUER": "https://identity.example/realms/test",
    "NETVRIO_JWT_AUDIENCE": "test-api",
    "NETVRIO_JWT_JWKS_URL": "https://identity.example/keys",
    "NETVRIO_OIDC_CLIENT_ID": "test-console",
}


@pytest.fixture(autouse=True)
def production(monkeypatch):
    monkeypatch.setenv("NETVRIO_ENV", "production")
    monkeypatch.setenv("NETVRIO_TENANT_AUTH_MODE", "JWT")
    monkeypatch.delenv("NETVRIO_JWT_HS256_SECRET", raising=False)
    for key, value in SETTINGS.items():
        monkeypatch.setenv(key, value)


def test_blueprint_checks_console_readiness():
    blueprint = Path(__file__).resolve().parents[3] / "render.yaml"
    assert "healthCheckPath: /health/oidc" in blueprint.read_text(encoding="utf-8")
    assert client.get("/health/oidc").json() == {"status": "ready"}
    assert client.get("/auth/config").json()["mode"] == "oidc"
    assert client.get("/audit", headers={"x-tenant-id": "demo"}).status_code == 401


@pytest.mark.parametrize("missing", SETTINGS)
def test_incomplete_configuration_blocks_rollout_but_keeps_liveness(monkeypatch, missing):
    monkeypatch.delenv(missing)
    response = client.get("/health/oidc")
    assert response.status_code == 503
    assert response.json() == {"detail": "Console sign-in unavailable"}
    assert client.get("/health").status_code == 200
    assert client.get("/audit", headers={"x-tenant-id": "demo"}).status_code in (401, 503)


@pytest.mark.parametrize(("key", "value"), [
    ("NETVRIO_ENV", "test"),
    ("NETVRIO_JWT_ISSUER", "http://identity.example"),
    ("NETVRIO_JWT_ISSUER", "https://"),
    ("NETVRIO_JWT_ISSUER", "https://identity.example/?invalid=query"),
    ("NETVRIO_JWT_ISSUER", "https://[invalid"),
    ("NETVRIO_JWT_JWKS_URL", "https:///keys"),
    ("NETVRIO_JWT_JWKS_URL", "https://identity.example:bad/keys"),
    ("NETVRIO_JWT_JWKS_URL", "https://user@identity.example/keys"),
    ("NETVRIO_JWT_HS256_SECRET", "s" * 40),
    ("NETVRIO_OIDC_CLIENT_ID", "   "),
])
def test_invalid_or_conflicting_sign_in_settings(monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    assert client.get("/health/oidc").status_code == 503


def test_shared_secret_alone_cannot_replace_render_jwks(monkeypatch):
    monkeypatch.delenv("NETVRIO_JWT_JWKS_URL")
    monkeypatch.setenv("NETVRIO_JWT_HS256_SECRET", "s" * 40)
    assert client.get("/health/oidc").status_code == 503

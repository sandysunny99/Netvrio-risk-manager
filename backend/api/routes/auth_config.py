"""Public sign-in configuration for the console (no secrets).

The console is a public OIDC client: it uses the authorization-code flow with PKCE against
NETVRIO_JWT_ISSUER and the client id NETVRIO_OIDC_CLIENT_ID, then sends the access token as a
bearer token. In test mode it keeps using the demo tenant header.
"""
import os
from urllib.parse import urlparse

from fastapi import APIRouter

from backend.api.dependencies import TestTenantAuthProvider, get_tenant_auth_provider

router = APIRouter()


def oidc_issuer_origin() -> str | None:
    """https origin of the configured issuer, for the console's CSP connect-src."""
    issuer = os.getenv("NETVRIO_JWT_ISSUER", "").strip()
    parsed = urlparse(issuer)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return f"https://{parsed.netloc}"


@router.get("/config")
def auth_config():
    if isinstance(get_tenant_auth_provider(), TestTenantAuthProvider):
        return {"mode": "test_header"}
    issuer = os.getenv("NETVRIO_JWT_ISSUER", "").strip()
    client_id = os.getenv("NETVRIO_OIDC_CLIENT_ID", "").strip()
    if not issuer.startswith("https://") or not client_id:
        return {"mode": "unconfigured"}
    return {
        "mode": "oidc",
        "issuer": issuer.rstrip("/"),
        "client_id": client_id,
        "scope": os.getenv("NETVRIO_OIDC_SCOPE", "openid profile").strip(),
    }

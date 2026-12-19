"""Public sign-in configuration for the console (no secrets).

The console is a public OIDC client: it uses the authorization-code flow with PKCE against
NETVRIO_JWT_ISSUER and the client id NETVRIO_OIDC_CLIENT_ID, then sends the access token as a
bearer token. In test mode it keeps using the demo tenant header.
"""
import os
from urllib.parse import urlparse

from fastapi import APIRouter

from backend.api.dependencies import TestTenantAuthProvider, get_tenant_auth_provider
from backend.auth import jwt_validator
from backend.runtime_env import is_production

router = APIRouter()


def _https_origin(url: str, *, issuer: bool = False) -> str | None:
    if not url.startswith("https://") or any(ch.isspace() or ch == "\\" for ch in url):
        return None
    try:
        parsed = urlparse(url)
        if not parsed.hostname or parsed.username is not None or any(c in parsed.netloc for c in ";,"):
            return None
        if parsed.fragment or (issuer and parsed.query) or parsed.port == 0:
            return None
    except ValueError:
        return None  # malformed host or invalid port
    return f"https://{parsed.netloc}"


def oidc_issuer_origin() -> str | None:
    """HTTPS origin of the issuer for the console's CSP connect-src."""
    return _https_origin(os.getenv("NETVRIO_JWT_ISSUER", "").strip(), issuer=True)


def render_oidc_ready() -> bool:
    """Check Render's JWKS deployment profile locally, without calling the IdP."""
    return (
        is_production()
        and jwt_validator.is_configured()
        and _https_origin(os.getenv("NETVRIO_JWT_JWKS_URL", "").strip()) is not None
        and oidc_issuer_origin() is not None
        and bool(os.getenv("NETVRIO_OIDC_CLIENT_ID", "").strip())
    )


@router.get("/config")
def auth_config():
    if isinstance(get_tenant_auth_provider(), TestTenantAuthProvider):
        return {"mode": "test_header"}
    issuer = os.getenv("NETVRIO_JWT_ISSUER", "").strip()
    client_id = os.getenv("NETVRIO_OIDC_CLIENT_ID", "").strip()
    if not oidc_issuer_origin() or not client_id:
        return {"mode": "unconfigured"}
    return {
        "mode": "oidc",
        "issuer": issuer.rstrip("/"),
        "client_id": client_id,
        "scope": os.getenv("NETVRIO_OIDC_SCOPE", "openid profile").strip(),
    }

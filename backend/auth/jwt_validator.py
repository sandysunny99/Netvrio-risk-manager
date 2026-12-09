"""JWT bearer-token validation (OIDC JWKS or a shared HS256 secret).

Configuration (environment):
  NETVRIO_JWT_ISSUER        required; exact `iss` match
  NETVRIO_JWT_AUDIENCE      required; must appear in `aud`
  NETVRIO_JWT_JWKS_URL      OIDC provider JWKS endpoint (RS256/ES256 tokens), e.g. Keycloak
                            https://<host>/realms/<realm>/protocol/openid-connect/certs
  NETVRIO_JWT_HS256_SECRET  alternative for a single self-hosted deployment; at least 32 bytes
  NETVRIO_JWT_TENANT_CLAIM  claim holding the tenant id (default `tenant_id`)
  NETVRIO_JWT_ROLES_CLAIM   claim holding the role list; dotted paths allowed, e.g.
                            `realm_access.roles` for Keycloak (default `roles`)

Exactly one of JWKS_URL or HS256_SECRET must be set. Anything missing fails closed with 503.
"""
from functools import lru_cache
import os
from typing import Any, FrozenSet, Optional

from fastapi import HTTPException
import jwt

from backend.auth.principal import Principal, Role

ASYMMETRIC_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"]
LEEWAY_SECONDS = 30
MIN_HS256_SECRET_BYTES = 32


class AuthConfigError(Exception):
    pass


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    # Keys are cached by PyJWKClient; an unknown `kid` triggers one refetch.
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=300, timeout=5)


def _settings() -> dict:
    issuer, audience = _env("NETVRIO_JWT_ISSUER"), _env("NETVRIO_JWT_AUDIENCE")
    jwks_url, secret = _env("NETVRIO_JWT_JWKS_URL"), _env("NETVRIO_JWT_HS256_SECRET")
    if not issuer or not audience:
        raise AuthConfigError("NETVRIO_JWT_ISSUER and NETVRIO_JWT_AUDIENCE are required")
    if bool(jwks_url) == bool(secret):
        raise AuthConfigError("Set exactly one of NETVRIO_JWT_JWKS_URL or NETVRIO_JWT_HS256_SECRET")
    if jwks_url and not jwks_url.startswith("https://"):
        raise AuthConfigError("NETVRIO_JWT_JWKS_URL must use https")
    if secret and len(secret.encode()) < MIN_HS256_SECRET_BYTES:
        raise AuthConfigError("NETVRIO_JWT_HS256_SECRET must be at least 32 bytes")
    return {
        "issuer": issuer,
        "audience": audience,
        "jwks_url": jwks_url,
        "secret": secret,
        "tenant_claim": _env("NETVRIO_JWT_TENANT_CLAIM") or "tenant_id",
        "roles_claim": _env("NETVRIO_JWT_ROLES_CLAIM") or "roles",
    }


def is_configured() -> bool:
    try:
        _settings()
        return True
    except AuthConfigError:
        return False


def _claim(claims: dict, path: str) -> Any:
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _roles(raw: Any) -> FrozenSet[Role]:
    if isinstance(raw, str):
        raw = raw.split()
    if not isinstance(raw, list):
        return frozenset()
    known = {r.value: r for r in Role}
    return frozenset(known[r] for r in raw if isinstance(r, str) and r in known)


def principal_from_token(token: str) -> Principal:
    try:
        cfg = _settings()
    except AuthConfigError:
        # Do not tell the caller which setting is missing.
        raise HTTPException(status_code=503, detail="Authentication not configured") from None

    try:
        if cfg["jwks_url"]:
            key: Any = _jwks_client(cfg["jwks_url"]).get_signing_key_from_jwt(token).key
            algorithms = ASYMMETRIC_ALGORITHMS
        else:
            key, algorithms = cfg["secret"], ["HS256"]
        claims = jwt.decode(
            token,
            key=key,
            algorithms=algorithms,
            audience=cfg["audience"],
            issuer=cfg["issuer"],
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError:  # includes PyJWKClientError (unknown kid, JWKS fetch failure)
        raise HTTPException(status_code=401, detail="Invalid token") from None

    tenant = _claim(claims, cfg["tenant_claim"])
    if not isinstance(tenant, str) or not tenant or len(tenant) > 100:
        raise HTTPException(status_code=403, detail="Token is not bound to a tenant")
    return Principal(
        subject=str(claims["sub"])[:200],
        tenant_id=tenant,
        roles=_roles(_claim(claims, cfg["roles_claim"])),
        auth_method="jwt",
    )


def bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()

"""Request authentication, tenant binding and role checks for the served API.

Every protected route depends on `get_current_principal` (directly or through `require_roles`).
The tenant always comes from the authenticated principal:
  * production: a validated JWT (see backend/auth/jwt_validator.py); the `x-tenant-id` header is ignored
  * test mode:  the demo `x-tenant-id` header, only when NETVRIO_ENV=test and
                NETVRIO_TENANT_AUTH_MODE is TEST (the default). A test-header principal holds every
                role so the local console keeps working; it never exists outside test mode.
"""
from abc import ABC, abstractmethod
import os
from typing import Callable

from fastapi import Depends, HTTPException, Request

from backend.auth import jwt_validator
from backend.auth.principal import ALL_ROLES, Principal, Role
from backend.runtime_env import is_test_env


class TenantAuthProvider(ABC):
    @abstractmethod
    def authenticate_principal(self, request: Request) -> Principal:
        pass

    def authenticate(self, request: Request) -> str:
        return self.authenticate_principal(request).tenant_id


class TestTenantAuthProvider(TenantAuthProvider):
    def authenticate_principal(self, request: Request) -> Principal:
        x_tenant = request.headers.get("x-tenant-id")
        if not x_tenant:
            raise HTTPException(status_code=401, detail="Missing tenant identification header (Test Mode)")
        if len(x_tenant) > 100:
            raise HTTPException(status_code=400, detail="Invalid tenant header")
        return Principal(subject="demo_user", tenant_id=x_tenant, roles=ALL_ROLES, auth_method="test_header")


class JWTTenantAuthProvider(TenantAuthProvider):
    def authenticate_principal(self, request: Request) -> Principal:
        token = jwt_validator.bearer_token(request.headers.get("authorization"))
        if token is None:
            # Configuration problems surface as 503 even without a token, so a misconfigured
            # deployment is obvious instead of looking like a client error.
            if not jwt_validator.is_configured():
                raise HTTPException(status_code=503, detail="Authentication not configured")
            raise HTTPException(
                status_code=401, detail="Missing bearer token", headers={"WWW-Authenticate": "Bearer"}
            )
        return jwt_validator.principal_from_token(token)


# Kept for imports that still use the old name.
ProductionTenantAuthProvider = JWTTenantAuthProvider


def get_tenant_auth_provider() -> TenantAuthProvider:
    auth_mode = os.environ.get("NETVRIO_TENANT_AUTH_MODE", "TEST").upper()
    if auth_mode == "TEST" and is_test_env():
        return TestTenantAuthProvider()
    return JWTTenantAuthProvider()


def get_current_principal(request: Request) -> Principal:
    # Resolve the provider per request so environment changes are honoured.
    principal = get_tenant_auth_provider().authenticate_principal(request)
    request.state.principal = principal
    return principal


def get_current_tenant(principal: Principal = Depends(get_current_principal)) -> str:
    return principal.tenant_id


def require_roles(*roles: Role) -> Callable[..., Principal]:
    """Dependency factory: the caller must hold at least one of `roles` (admin always passes)."""
    accepted = frozenset(roles) | {Role.ADMIN}

    def _check(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.roles.intersection(accepted):
            raise HTTPException(status_code=403, detail="Insufficient role")
        return principal

    return _check


def get_webhook_secret() -> str:
    secret = os.environ.get("WEBHOOK_SECRET")
    if not secret:
        if is_test_env():
            return "dummy_webhook_secret"
        raise HTTPException(status_code=500, detail="Server Configuration Error: Missing WEBHOOK_SECRET")
    return secret

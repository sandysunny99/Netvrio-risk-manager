"""Authentication and role-based access for the served API (`backend.api.app`).

Production: every request carries an OIDC/JWT bearer token. Signature, issuer, audience and expiry
are always validated, and the tenant comes from a token claim, never from a client header.
Test mode (NETVRIO_ENV=test and NETVRIO_TENANT_AUTH_MODE=TEST): the demo `x-tenant-id` header is
still accepted so the local console and the test suite work without an identity provider.
"""
from backend.auth.principal import ALL_ROLES, Principal, Role

__all__ = ["ALL_ROLES", "Principal", "Role"]

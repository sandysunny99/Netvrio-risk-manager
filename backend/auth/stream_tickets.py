"""Short-lived tickets for the SSE stream.

Browsers' EventSource cannot send an Authorization header, and a long-lived bearer token in a URL
ends up in proxy and access logs. So an authenticated client first calls
`POST /live/stream-ticket` and opens `/live/events?ticket=...` with a ticket that is valid for
60 seconds, bound to one tenant and subject, and usable only for the stream audience.

The signing key is NETVRIO_STREAM_TICKET_SECRET (>= 32 bytes). Without it a random per-process key
is used, which is fine for one API instance; with several instances behind a load balancer set
the variable so every instance accepts every other instance's tickets.
"""
from functools import lru_cache
import os
import secrets
import time

from fastapi import HTTPException
import jwt

from backend.auth.principal import Principal, Role

TICKET_TTL_SECONDS = 60
_AUDIENCE = "netvrio-live-stream"
_ISSUER = "netvrio-api"


@lru_cache(maxsize=1)
def _process_key() -> str:
    return secrets.token_urlsafe(48)


def _key() -> str:
    configured = os.getenv("NETVRIO_STREAM_TICKET_SECRET", "").strip()
    if configured and len(configured.encode()) >= 32:
        return configured
    return _process_key()


def issue(principal: Principal) -> dict:
    now = int(time.time())
    token = jwt.encode(
        {
            "iss": _ISSUER,
            "aud": _AUDIENCE,
            "sub": principal.subject,
            "tenant_id": principal.tenant_id,
            "roles": sorted(r.value for r in principal.roles),
            "iat": now,
            "exp": now + TICKET_TTL_SECONDS,
        },
        _key(),
        algorithm="HS256",
    )
    return {"ticket": token, "expires_in": TICKET_TTL_SECONDS}


def redeem(ticket: str) -> Principal:
    try:
        claims = jwt.decode(
            ticket,
            _key(),
            algorithms=["HS256"],
            audience=_AUDIENCE,
            issuer=_ISSUER,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired stream ticket") from None
    known = {r.value: r for r in Role}
    return Principal(
        subject=claims["sub"],
        tenant_id=claims["tenant_id"],
        roles=frozenset(known[r] for r in claims.get("roles", []) if r in known),
        auth_method="stream_ticket",
    )

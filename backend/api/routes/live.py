"""Real-time endpoints: Server-Sent Events feed, snapshot and live traffic generator controls."""
import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from backend.api.dependencies import TestTenantAuthProvider, get_current_principal, get_tenant_auth_provider
from backend.auth import stream_tickets
from backend.auth.principal import ALL_ROLES, Principal, Role
from backend.realtime.bus import event_bus
from backend.realtime.generator import get_generator
from backend.runtime_env import demo_mode_enabled

router = APIRouter()

HEARTBEAT_SECONDS = 15.0


def get_stream_principal(
    request: Request,
    tenant: Optional[str] = Query(default=None, max_length=100),
    ticket: Optional[str] = Query(default=None, max_length=4096),
) -> Principal:
    """Authenticate stream-style GET endpoints.

    Order: a short-lived `?ticket=` (EventSource cannot send headers), then the normal provider
    (bearer JWT in production, demo header in test mode). The `?tenant=` query fallback is only
    honoured by the TEST provider; production ignores it and requires a ticket or a bearer token.
    """
    if ticket:
        return stream_tickets.redeem(ticket)
    provider = get_tenant_auth_provider()
    if tenant and not request.headers.get("x-tenant-id") and isinstance(provider, TestTenantAuthProvider):
        return Principal(subject="demo_user", tenant_id=tenant, roles=ALL_ROLES, auth_method="test_header")
    return provider.authenticate_principal(request)


def require_stream_roles(*roles: Role):
    accepted = frozenset(roles) | {Role.ADMIN}

    def _check(principal: Principal = Depends(get_stream_principal)) -> Principal:
        if not principal.roles.intersection(accepted):
            raise HTTPException(status_code=403, detail="Insufficient role")
        return principal

    return _check


_stream_reader = require_stream_roles(Role.ANALYST, Role.AUDITOR)
_operator = require_stream_roles()  # admin only


def get_stream_tenant(principal: Principal = Depends(_stream_reader)) -> str:
    return principal.tenant_id


def get_operator_tenant(principal: Principal = Depends(_operator)) -> str:
    return principal.tenant_id


def require_demo_mode() -> None:
    if not demo_mode_enabled():
        raise HTTPException(status_code=404, detail="Not Found")


def _sse(event: dict) -> str:
    return f"id: {event.get('seq', '')}\nevent: decision\ndata: {json.dumps(event, separators=(',', ':'), default=str)}\n\n"


@router.post("/stream-ticket")
def stream_ticket(principal: Principal = Depends(get_current_principal)):
    """Exchange a bearer token (or the demo header in test mode) for a 60-second stream ticket."""
    if not principal.has_any(Role.ANALYST, Role.AUDITOR, Role.ADMIN):
        raise HTTPException(status_code=403, detail="Insufficient role")
    return stream_tickets.issue(principal)


@router.get("/events")
async def stream_events(request: Request, tenant_id: str = Depends(get_stream_tenant)):
    queue = event_bus.subscribe(tenant_id)

    async def body():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield _sse(event)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            event_bus.unsubscribe(tenant_id, queue)

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@router.get("/snapshot")
def snapshot(limit: int = Query(default=200, ge=1, le=500), tenant_id: str = Depends(get_stream_tenant)):
    gen = get_generator(tenant_id).status() if demo_mode_enabled() else None
    return {
        "events": event_bus.recent(tenant_id, limit),
        "subscribers": event_bus.subscriber_count(tenant_id),
        "generator": gen,
    }


class GeneratorUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    running: Optional[bool] = None
    rate_per_sec: Optional[float] = Field(default=None, ge=0.2, le=20.0)
    attack_ratio: Optional[float] = Field(default=None, ge=0.0, le=0.9)
    risky_ratio: Optional[float] = Field(default=None, ge=0.0, le=0.9)


@router.get("/generator")
def generator_status(tenant_id: str = Depends(get_operator_tenant), _: None = Depends(require_demo_mode)):
    return get_generator(tenant_id).status()


@router.post("/generator")
async def update_generator(
    update: GeneratorUpdate,
    tenant_id: str = Depends(get_operator_tenant),
    _: None = Depends(require_demo_mode),
):
    gen = get_generator(tenant_id)
    gen.configure(update.rate_per_sec, update.attack_ratio, update.risky_ratio)
    if update.running is True:
        gen.start()
    elif update.running is False:
        await gen.stop()
    return gen.status()

"""Shared path for payment-gateway adapters (Razorpay, YouPI-PG).

After the adapter has verified the gateway's own signature and normalized the event, this
re-signs it with the internal secret and runs the single protected pipeline. Gateways retry
deliveries they think failed, so a delivery that was already processed is acknowledged with
200 "duplicate" instead of an error (an error would make the gateway retry for up to an hour).
"""
import hashlib
import hmac
import json
import os
import uuid

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from backend.api.data_mode import resolve_data_mode
from backend.api.dependencies import get_webhook_secret
from backend.api.routes.webhooks import process_and_publish
from backend.ingest.inbox import InboxKey, get_inbox
from backend.runtime_env import is_production, is_test_env

DEMO_TENANT = "tenant_123"


def gateway_tenant(env_var: str) -> str:
    """The tenant a gateway webhook secret belongs to.

    A gateway signs with one merchant-level secret, so the tenant is bound by configuration, not by
    the request. Outside test mode a missing binding is a configuration error (fail closed) rather
    than silently filing real payments under the demo tenant.
    """
    tenant = os.getenv(env_var, "").strip()
    if tenant:
        return tenant
    if is_test_env():
        return DEMO_TENANT
    raise HTTPException(status_code=503, detail=f"Server Configuration Error: Missing {env_var}")


def tenant_for_status(env_var: str):
    """Status endpoints are unauthenticated, so production does not reveal the tenant id."""
    if is_production():
        return None
    return os.getenv(env_var, "").strip() or (DEMO_TENANT if is_test_env() else None)


def run_gateway_event(normalized: dict, tenant_id: str, request: Request, source: str, scenario: str) -> JSONResponse:
    key = InboxKey(source, resolve_data_mode(source).value, tenant_id, normalized["event_id"])
    if get_inbox().is_decided(key):
        return JSONResponse({"status": "duplicate", "event_id": normalized["event_id"]})
    internal_secret = get_webhook_secret()
    body = json.dumps(normalized, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(internal_secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    correlation_id = getattr(request.state, "correlation_id", f"corr_{uuid.uuid4()}")
    result = process_and_publish(body, sig, tenant_id, internal_secret, correlation_id, source=source, scenario=scenario)
    return JSONResponse(result)

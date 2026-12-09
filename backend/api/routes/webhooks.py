from contextlib import contextmanager
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import time
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from backend.api.data_mode import DataMode, resolve_data_mode
from backend.api.dependencies import get_webhook_secret, require_roles
from backend.api.models import WebhookPayload
from backend.api.ratelimit import ingest_limit, limiter
from backend.audit.audit_log import SqlAuditRepository
from backend.auth.principal import Principal, Role
from backend.cases.store import get_case_store, pseudonym
from backend.evidence.builder import EvidenceBuilder
from backend.ingest.inbox import ClaimResult, InboxKey, body_digest, get_inbox
from backend.llm.chain import budget as llm_budget
from backend.llm.chain import build_active, scope_all
from backend.llm.policy import validate_llm_advisory
from backend.llm.router import RiskLLMRouter
from backend.llm.schemas import RiskLLMRequest
from backend.ml.features import from_live_event
from backend.ml.scorer import escalation_enabled, escalation_threshold, ml_scorer
from backend.observability.tracing import tracer
from backend.policy.engine import PolicyEngine
from backend.policy.models import MerchantPolicy, SecurityValidationResult
from backend.realtime.bus import event_bus
from backend.realtime.velocity import get_behaviour_tracker
from backend.risk.engine import DeterministicRiskEngine
from backend.risk.models import ActionDecision
from backend.risk.zombie_card_saver import ZombieCardSaver
from backend.runtime_env import demo_mode_enabled
from backend.security.dlp import redact_sensitive_data
from backend.security.hmac import verify_hmac_sha256
from backend.security.honeytokens import matched_honeytoken, signed_with_honey_secret
from backend.security.pii import FREE_TEXT_FIELDS, pii_scrubber
from backend.security.replay import verify_timestamp
from backend.security.tenant import TenantContext
from backend.threat_intel.exposure import exposure_store, exposure_trust_min
from backend.threat_intel.service import threat_intel
from backend.threat_intel.store import ThreatMatch, mask_ip

logger = logging.getLogger(__name__)
router = APIRouter()


class _SkipLLM(Exception):
    """Internal control flow: the advisory call is intentionally skipped."""

risk_engine = DeterministicRiskEngine()
zombie_saver = ZombieCardSaver(allow_raw_reference=False)
evidence_builder = EvidenceBuilder()
llm_router = RiskLLMRouter(providers=build_active())
policy_engine = PolicyEngine()
db_url = os.environ.get("AUDIT_DB_URL", "sqlite:///netvrio_audit.db")
audit_repo = SqlAuditRepository(db_url)



class DemoWebhookData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: float
    currency: Optional[str] = "USD"
    ip_address: Optional[str] = None
    user_input: Optional[str] = None
    note: Optional[str] = None
    card_lifecycle: Optional[str] = None
    recent_reuse_count: Optional[int] = None
    trusted_compromise_assertion: Optional[bool] = None
    velocity_1h: Optional[int] = None

class DemoWebhookPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str
    merchant_id: str
    timestamp: int
    event_type: Optional[str] = "payment.attempt"
    token: Optional[str] = None
    data: DemoWebhookData

@router.post("/demo/sign")
async def sign_demo_payload(payload: DemoWebhookPayload):
    # Phase 2: Enforce BOTH NETVRIO_ENV != production AND NETVRIO_DEMO_MODE=true
    if not demo_mode_enabled():
        raise HTTPException(status_code=404, detail="Not Found")

    secret = get_webhook_secret().encode("utf-8")
    body = json.dumps(payload.model_dump(), separators=(',', ':')).encode("utf-8")
    signature = hmac.new(secret, body, hashlib.sha256).hexdigest()

    # `signed_body` is the exact byte sequence that was signed. Browser clients must send
    # it verbatim: re-serializing `payload` in JS changes floats (100.0 -> 100) and breaks HMAC.
    return {
        "signature": signature,
        "payload": json.loads(body.decode("utf-8")),
        "signed_body": body.decode("utf-8"),
    }


def _count(value) -> int:
    """A caller-supplied velocity hint; anything that is not a non-negative number counts as no hint."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return 0
    return int(value)


def normalize_risk_input(payload_obj: WebhookPayload, safe_payload: dict) -> dict:
    data = safe_payload.get("data", {})
    return {
        "event_id": payload_obj.event_id,
        "merchant_id": payload_obj.merchant_id,
        # Missing values stay None: the risk engine reports them as missing inputs (NRM-09).
        "customer_id": data.get("customer_id") or None,
        "amount": data.get("amount"),
        "velocity_1h": _count(data.get("velocity_1h")),
    }

def normalize_zombie_input(payload_obj: WebhookPayload, safe_payload: dict) -> dict:
    data = safe_payload.get("data", {})
    return {
        "event_id": payload_obj.event_id,
        "merchant_id": payload_obj.merchant_id,
        "recent_reuse_count": data.get("recent_reuse_count") if data.get("recent_reuse_count") is not None else 0,
        "card_lifecycle": data.get("card_lifecycle", "ACTIVE"),
        "trusted_compromise_assertion": data.get("trusted_compromise_assertion", False)
    }

def normalize_evidence_input(payload_obj: WebhookPayload, safe_payload: dict) -> dict:
    data = safe_payload.get("data", {})
    return {
        "event_id": payload_obj.event_id,
        "merchant_id": payload_obj.merchant_id,
        "timestamp": payload_obj.timestamp,
        "amount": data.get("amount"),
        "currency": data.get("currency"),
        "ip_address": data.get("ip_address"),
        "note": data.get("note")
    }

@contextmanager
def _claim_event(key: InboxKey, digest: str, span):
    """Claim the event in the durable inbox; mark it decided on success, failed on any error."""
    inbox = get_inbox()
    outcome = inbox.claim(key, digest)
    if outcome is ClaimResult.QUARANTINED:
        span.set_attribute("status", "error_quarantined")
        raise HTTPException(status_code=409, detail="Conflicting body for an existing event id; quarantined")
    if outcome is ClaimResult.DUPLICATE:
        span.set_attribute("status", "error_replay")
        raise HTTPException(status_code=401, detail="Replay or stale timestamp detected")
    if outcome is ClaimResult.IN_FLIGHT:
        span.set_attribute("status", "error_idempotency")
        raise HTTPException(status_code=409, detail="Duplicate event")
    try:
        yield
    except BaseException as exc:
        # Without this a crash after the claim turns the provider's retry into a "duplicate"
        # and the payment is never decided.
        inbox.release(key, type(exc).__name__)
        raise
    inbox.complete(key)


def run_pipeline(
    raw_body: bytes,
    x_signature: Optional[str],
    tenant_id: str,
    webhook_secret: str,
    correlation_id: str,
    data_mode: Optional[DataMode] = None,
    provider: str = "api",
) -> dict:
    """The single protected decision path. Raises HTTPException on any ingress-security failure.

    Used by the HTTP webhook route, the live traffic generator and the Razorpay adapter so every
    event — synthetic or real — goes through identical controls.
    """
    data_mode = data_mode or resolve_data_mode("api")
    with tracer.start_as_current_span("process_payment_webhook", record_exception=False) as span:
        span.set_attribute("tenant_id", tenant_id)
        span.set_attribute("data_mode", data_mode.value)
        span.set_attribute("correlation_id", correlation_id)

        # 1. HMAC Verification FIRST
        if not x_signature or not verify_hmac_sha256(webhook_secret, raw_body, x_signature):
            if signed_with_honey_secret(raw_body, x_signature):
                span.set_attribute("status", "error_honeytoken")
                raise HTTPException(status_code=401, detail="Invalid signature (honeytoken secret)")
            span.set_attribute("status", "error_hmac")
            raise HTTPException(status_code=401, detail="Invalid signature")

        # 2. Strict Pydantic Validation
        try:
            payload_obj = WebhookPayload.model_validate_json(raw_body)
            payload = payload_obj.model_dump(exclude_none=True)
            if payload_obj.merchant_id != tenant_id:
                span.set_attribute("status", "error_tenant_mismatch")
                raise HTTPException(status_code=403, detail="Tenant mismatch")
        except ValidationError:
            span.set_attribute("status", "error_validation")
            # `from None` drops the pydantic chain: its message embeds the raw rejected values.
            raise HTTPException(status_code=400, detail="Schema validation failed") from None

        # 2b. Raw PAN is rejected before any state is mutated (idempotency, risk, audit)
        if payload_obj.card_pan or payload_obj.pan:
            span.set_attribute("status", "error_raw_pan")
            raise HTTPException(
                status_code=400,
                detail="Raw account numbers (PAN) are strictly forbidden in this endpoint. "
                "Provide a vaulted token or approved fingerprint.",
            )

        event_id = payload_obj.event_id
        timestamp = payload_obj.timestamp
        merchant_id = payload_obj.merchant_id

        span.set_attribute("event_id", event_id)
        span.set_attribute("merchant_id", merchant_id)

        # 3. Timestamp Verification (duplicates are caught by the durable inbox claim in step 5)
        if not verify_timestamp(timestamp):
            span.set_attribute("status", "error_replay")
            raise HTTPException(status_code=401, detail="Replay or stale timestamp detected")

        # 4. Tenant Context Isolation Enforced Logically
        # 5. Idempotency claim, released again if the event is not decided and audited
        with TenantContext(tenant_id), _claim_event(
            InboxKey(provider, data_mode.value, tenant_id, event_id), body_digest(payload), span
        ):
            # 6. DLP / Redaction
            safe_payload = redact_sensitive_data(payload)
            # 6a. Presidio PII masking of customer free text before evidence, audit, stream or LLM
            pii_found: set = set()
            safe_data = safe_payload.get("data") if isinstance(safe_payload.get("data"), dict) else {}
            for field in FREE_TEXT_FIELDS:
                if isinstance(safe_data.get(field), str):
                    safe_data[field], found = pii_scrubber.scrub(safe_data[field])
                    pii_found.update(found)
            # Telemetry is sanitized implicitly via span processors in production, but we explicitly sanitize span attributes here too

            # Phase 4: Explicit adapters, no arbitrary flattening
            risk_input = normalize_risk_input(payload_obj, safe_payload)
            zombie_input = normalize_zombie_input(payload_obj, safe_payload)

            # 6b. Observed behaviour (sliding windows over accepted traffic) — never lower than supplied signals
            observed = get_behaviour_tracker().observe(
                tenant_id, risk_input.get("customer_id"), payload_obj.token or payload_obj.fingerprint,
                zombie_input.get("card_lifecycle"),
            )
            if observed["velocity_1h"] is not None:
                risk_input["velocity_1h"] = max(risk_input["velocity_1h"], observed["velocity_1h"])
            if observed["recent_reuse_count"] is not None:
                zombie_input["recent_reuse_count"] = max(zombie_input["recent_reuse_count"], observed["recent_reuse_count"])

            # 6c. Threat intelligence (local indicator store; evidence only, policy still decides)
            raw_data = payload_obj.data if isinstance(payload_obj.data, dict) else {}
            credential_ref = payload_obj.token or payload_obj.fingerprint
            ti_matches = threat_intel.assess(tenant_id, payload_obj.event_id, raw_data.get("ip_address"), credential_ref)
            risk_input["threat_matches"] = [(m.category, m.confidence, m.stale) for m in ti_matches if m.indicator_type == "ip"]
            if any(m.category == "revoked_token" for m in ti_matches):
                zombie_input["token_revoked"] = True

            # 6c-bis. Honeytokens: decoy ids planted in data stores; a hit means that store leaked.
            honeytoken_hit = matched_honeytoken([
                payload_obj.token, payload_obj.fingerprint, raw_data.get("card_id"), raw_data.get("customer_id"),
            ]) is not None
            span.set_attribute("honeytoken_hit", honeytoken_hit)

            # 6d. Card exposure monitoring (fingerprints reported by the exposure collector)
            exposure = exposure_store.is_exposed(tenant_id, payload_obj.token, payload_obj.fingerprint)
            if exposure:
                # Only a confident report counts as a compromise (revoke + block). A low-confidence
                # sighting, e.g. an unverified paste, stays evidence: it is shown and feeds the ML score.
                if exposure.confidence >= exposure_trust_min():
                    zombie_input["trusted_compromise_assertion"] = True
                ti_matches.append(ThreatMatch("card", exposure.fingerprint[:7] + "…", exposure.source,
                                              "card_exposed", exposure.confidence))
            exposure_store.link(tenant_id, payload_obj.token, payload_obj.fingerprint)
            evidence_input = normalize_evidence_input(payload_obj, safe_payload)

            # 7. Deterministic Risk
            with tracer.start_as_current_span("deterministic_risk", record_exception=False):
                risk_assessment = risk_engine.analyze(risk_input, correlation_id)
                span.set_attribute("risk_score", risk_assessment.risk_score)
                span.set_attribute("risk_level", risk_assessment.risk_level)

            # 8. Zombie Card Saver
            with tracer.start_as_current_span("zombie_card_saver", record_exception=False):
                zombie_ref = payload_obj.token or payload_obj.fingerprint or "unknown"
                zombie_assessment = zombie_saver.analyze(zombie_ref, tenant_id, merchant_id, zombie_input)

            # 8b. ML second opinion (LightGBM + TreeSHAP reasons). Fail-safe: None when unavailable.
            with tracer.start_as_current_span("ml_second_opinion", record_exception=False):
                exposure_conf = next((m.confidence for m in ti_matches if m.category == "card_exposed"), None)
                ml_assessment = ml_scorer.score(from_live_event(
                    amount=risk_input.get("amount"),
                    velocity=risk_input.get("velocity_1h"),
                    data=raw_data,
                    exposure_confidence=exposure_conf,
                    token_revoked=bool(zombie_input.get("token_revoked")),
                    zombie_signals=list(zombie_assessment.signals),
                    lifecycle=zombie_input.get("card_lifecycle"),
                ))
                ml_escalate = bool(
                    ml_assessment and escalation_enabled() and ml_assessment["probability"] >= escalation_threshold()
                )
                if ml_assessment:
                    ml_assessment["escalation_threshold"] = escalation_threshold()
                    ml_assessment["escalated"] = False

            # 9. Evidence Creation
            with tracer.start_as_current_span("evidence_builder", record_exception=False):
                evidence = evidence_builder.build(evidence_input, risk_assessment.risk_factors, zombie_assessment)

            # 10. LLM Advisory
            with tracer.start_as_current_span("llm_advisory", record_exception=False) as llm_span:
                # Compile trusted evidence IDs for validation
                trusted_evidence_ids = {event_id}
                if evidence and hasattr(evidence, 'evidence_id'):
                    trusted_evidence_ids.add(evidence.evidence_id)
                elif evidence and isinstance(evidence, dict) and "evidence_id" in evidence:
                    trusted_evidence_ids.add(evidence["evidence_id"])
                if risk_assessment and risk_assessment.evidence_ids:
                    trusted_evidence_ids.update(risk_assessment.evidence_ids)
                if zombie_assessment and zombie_assessment.evidence_ids:
                    trusted_evidence_ids.update(zombie_assessment.evidence_ids)

                llm_response = None
                audit_metadata = {}
                # Advisory only, so spend calls where an analyst may look: anything not plainly safe.
                flagged = (
                    str(getattr(risk_assessment.risk_level, "value", risk_assessment.risk_level)) != "LOW"
                    or bool(zombie_assessment.signals)
                    or bool(ti_matches)
                    or bool(ml_assessment and ml_assessment["probability"] >= 0.5)
                )
                skip_reason = None
                if not (scope_all() or flagged):
                    skip_reason = "NOT_FLAGGED"
                elif not llm_budget.take():
                    skip_reason = "BUDGET_EXCEEDED"
                if skip_reason:
                    audit_metadata = {"provider": None, "status": "SKIPPED", "failure_reason": skip_reason}
                try:
                    if skip_reason:
                        raise _SkipLLM()
                    llm_req = RiskLLMRequest.from_risk_context(
                        event_id=event_id,
                        merchant_id=merchant_id,
                        risk_assessment=risk_assessment,
                        evidence_package=evidence,
                        dlp_payload=payload
                    )
                    llm_response, audit_metadata = llm_router.analyze(llm_req)

                    llm_span.set_attribute("provider", audit_metadata.get("provider") or "UNAVAILABLE")
                    llm_span.set_attribute("llm_status", audit_metadata.get("status", "FAILED"))
                    llm_span.set_attribute("failure_reason", audit_metadata.get("failure_reason") or "")
                    llm_span.set_attribute("latency", audit_metadata.get("latency", 0.0))

                    # Validate evidence citing and prompt injections
                    if llm_response:
                        llm_response = validate_llm_advisory(llm_response, list(trusted_evidence_ids))
                        if not llm_response:
                            llm_span.set_attribute("evidence_validation_failure", True)

                except _SkipLLM:
                    llm_span.set_attribute("llm_status", "SKIPPED")
                except Exception as e:
                    llm_span.set_attribute("provider_state", "UNAVAILABLE")
                    llm_span.set_attribute("failure_reason", f"EXCEPTION: {type(e).__name__}")
                    llm_response = None

                if llm_response:
                    llm_span.set_attribute("llm_decision", llm_response.recommended_action)
                else:
                    llm_span.set_attribute("llm_decision", "UNAVAILABLE")


            # 11. Deterministic Policy Engine
            with tracer.start_as_current_span("policy_engine", record_exception=False):
                sec_valid = SecurityValidationResult(is_valid_signature=True, is_idempotent=True, is_not_replayed=True, is_valid_tenant=True)
                merchant_policy = MerchantPolicy(merchant_id=merchant_id, auto_block_threshold=90.0, auto_review_threshold=50.0, require_step_up_for_zombie=True)

                zombie_rem = None
                if zombie_assessment.recommendation == "REVOKE_TOKEN":
                    zombie_rem = ActionDecision.BLOCK
                elif zombie_assessment.recommendation == "REQUIRE_STEP_UP":
                    zombie_rem = ActionDecision.REVIEW

                policy_decision = policy_engine.evaluate(
                    risk_assessment=risk_assessment,
                    merchant_policy=merchant_policy,
                    security_validation=sec_valid,
                    zombie_remediation=zombie_rem,
                    ml_escalation=ml_escalate,
                    honeytoken_hit=honeytoken_hit,
                )
                if ml_assessment:
                    ml_assessment["escalated"] = "ML_SECOND_OPINION_REVIEW" in policy_decision.reason_codes
                span.set_attribute("decision", policy_decision.decision)

            # 11b. Feed confirmed outcomes back into threat intelligence
            threat_intel.learn(
                tenant_id,
                token=credential_ref,
                ip_address=raw_data.get("ip_address"),
                zombie_recommendation=getattr(zombie_assessment.recommendation, "value", zombie_assessment.recommendation),
                compromised_source="COMPROMISED_SOURCE" in zombie_assessment.signals,
            )

            # 12. Persistent Audit
            with tracer.start_as_current_span("audit_log", record_exception=False):
                audit_record = {
                    "audit_id": f"aud_{tenant_id}_{event_id}",
                    "event_id": event_id,
                    "merchant_id": merchant_id,
                    "correlation_id": correlation_id,
                    "timestamp": int(time.time()),
                    "record_type": "decision",
                    "data_mode": data_mode.value,
                    "decision": policy_decision.decision,
                    "reason_codes": policy_decision.reason_codes,
                    "risk_score": risk_assessment.risk_score,
                    "risk_level": risk_assessment.risk_level,
                    "zombie_detected": len(getattr(zombie_assessment, "signals", [])) > 0,
                    "threat_matches": [{"source": m.source, "category": m.category, "stale": m.stale} for m in ti_matches],
                    "ml_probability": ml_assessment["probability"] if ml_assessment else None,
                    "missing_inputs": list(risk_assessment.missing_inputs),
                }
                audit_hash = audit_repo.append_record(audit_record)

            # 12b. Case management: REVIEW and BLOCK decisions open a fraud case (never fails the payment)
            case_id = None
            if policy_decision.decision in ("REVIEW", "BLOCK"):
                case_id = _open_case(
                    tenant_id, event_id, policy_decision, risk_assessment, risk_input, zombie_assessment,
                    zombie_input, ti_matches, ml_assessment, observed, raw_data, credential_ref,
                    audit_record["audit_id"], data_mode.value,
                )

            # 13. Response
            span.set_attribute("status", "success")
            return {
                "correlation_id": correlation_id,
                "event_id": event_id,
                "decision": policy_decision.decision,
                "data_mode": data_mode.value,
                "risk_assessment": risk_assessment.model_dump(),
                "evidence_ids": risk_assessment.evidence_ids,
                "audit_id": audit_record["audit_id"],
                "audit_hash": audit_hash,
                "case_id": case_id,
                "threat_intel": [m.to_dict() for m in ti_matches],
                "ml_assessment": ml_assessment,
                "pii_masked": sorted(pii_found),
                "honeytoken": honeytoken_hit,
                "zombie_signal": {
                    "impact": getattr(zombie_assessment, 'impact', None),
                    "severity": getattr(zombie_assessment, 'severity', None),
                    "recommendation": getattr(zombie_assessment, 'recommendation', None)
                } if len(getattr(zombie_assessment, 'signals', [])) > 0 else None,
                "ai_advisory": {
                    "provider": (audit_metadata or {}).get("provider") or "UNAVAILABLE",
                    "status": (audit_metadata or {}).get("status") or "FAILED",
                    "reason": (audit_metadata or {}).get("failure_reason"),
                    "explanation": (getattr(llm_response, "explanation", None) or "")[:500] if llm_response else None,
                    "recommended_action": getattr(llm_response, 'recommended_action', 'UNAVAILABLE') if llm_response else 'UNAVAILABLE',
                    "evidence_ids": getattr(llm_response, 'cited_evidence_ids', []) if llm_response else []
                }
            }


def _open_case(tenant_id, event_id, policy_decision, risk_assessment, risk_input, zombie_assessment, zombie_input,
               ti_matches, ml_assessment, observed, raw_data, credential_ref, audit_id, data_mode) -> Optional[str]:
    """Store a pseudonymized snapshot for investigation. Raw identifiers never leave this function."""
    try:
        ip = raw_data.get("ip_address")
        ip_ref = None
        if isinstance(ip, str):
            try:
                ip_ref = "ip_" + mask_ip(ipaddress.ip_address(ip.strip()))
            except ValueError:
                ip_ref = None
        signals = list(getattr(zombie_assessment, "signals", []) or [])
        snapshot = {
            "amount": risk_input.get("amount"),
            "currency": str(raw_data.get("currency"))[:3] if raw_data.get("currency") else None,
            "risk_score": risk_assessment.risk_score,
            "risk_level": risk_assessment.risk_level,
            "reason_codes": list(policy_decision.reason_codes),
            "risk_factors": [f.model_dump() for f in risk_assessment.risk_factors],
            "missing_inputs": list(risk_assessment.missing_inputs),
            "observed": dict(observed),
            "zombie": {"signals": signals,
                       "severity": getattr(getattr(zombie_assessment, "severity", None), "value", None),
                       "recommendation": getattr(getattr(zombie_assessment, "recommendation", None), "value", None),
                       "lifecycle": zombie_input.get("card_lifecycle")} if signals else None,
            "threat_matches": [{"source": m.source, "category": m.category, "confidence": m.confidence,
                                "stale": m.stale, "indicator_type": m.indicator_type} for m in ti_matches],
            "ml": {"probability": ml_assessment.get("probability")} if ml_assessment else None,
            "entities": {
                "customer": pseudonym("customer", risk_input.get("customer_id")),
                "token": pseudonym("token", credential_ref),
                "device": pseudonym("device", raw_data.get("device_id") if isinstance(raw_data.get("device_id"), str) else None),
                "ip": ip_ref,
            },
            "headline": (risk_assessment.risk_factors[0].description if risk_assessment.risk_factors
                         else (signals[0].replace("_", " ").lower() if signals else ", ".join(policy_decision.reason_codes))),
            "observed_at": time.time(),
        }
        return get_case_store().open_case(tenant_id, event_id, policy_decision.decision, snapshot,
                                          audit_id=audit_id, data_mode=data_mode)
    except Exception as exc:  # noqa: BLE001 - case creation must never fail the payment decision
        logger.warning("case creation failed: %s", type(exc).__name__)
        return None


def _event_summary(result: dict, payload_meta: dict) -> dict:
    risk = result.get("risk_assessment") or {}
    return {
        "outcome": "DECIDED",
        "event_id": result.get("event_id"),
        "correlation_id": result.get("correlation_id"),
        "decision": result.get("decision"),
        "data_mode": result.get("data_mode"),
        "missing_inputs": risk.get("missing_inputs") or [],
        "risk_score": risk.get("risk_score"),
        "risk_level": risk.get("risk_level"),
        "risk_factors": [f.get("name") for f in risk.get("risk_factors", [])],
        "zombie": result.get("zombie_signal"),
        "ai_provider": (result.get("ai_advisory") or {}).get("provider", "UNAVAILABLE"),
        "ai": {k: (result.get("ai_advisory") or {}).get(k) for k in ("status", "reason", "recommended_action", "explanation")},
        "threat": result.get("threat_intel") or [],
        "ml": result.get("ml_assessment"),
        "pii_masked": result.get("pii_masked") or [],
        "honeytoken": bool(result.get("honeytoken")),
        "audit_id": result.get("audit_id"),
        **payload_meta,
    }


def _rejection_summary(exc: HTTPException, payload_meta: dict, correlation_id: str) -> dict:
    return {
        "outcome": "REJECTED",
        "event_id": payload_meta.get("event_id"),
        "correlation_id": correlation_id,
        "http_status": exc.status_code,
        "rejected_stage": stage_for_rejection(exc),
        "reason": exc.detail if isinstance(exc.detail, str) else "Rejected",
        **payload_meta,
    }


def stage_for_rejection(exc: HTTPException) -> str:
    """Map the pipeline's own rejection to the control that fired (mirrors the order in run_pipeline)."""
    detail = str(exc.detail).lower()
    if "honeytoken" in detail:
        return "honeytoken"
    if "signature" in detail:
        return "hmac"
    if "tenant" in detail:
        return "tenant"
    if "pan" in detail or "account number" in detail:
        return "pan"
    if "replay" in detail or "stale" in detail:
        return "replay"
    if "duplicate" in detail:
        return "idempotency"
    if exc.status_code in (400, 422):
        return "schema"
    return "unknown"


def _safe_payload_meta(raw_body: bytes) -> dict:
    """Display-only metadata for the live feed. Never includes PAN, tokens or free text."""
    try:
        data = json.loads(raw_body)
    except (ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    inner = data.get("data") if isinstance(data.get("data"), dict) else {}
    amount = inner.get("amount")
    return {
        "event_id": str(data.get("event_id", ""))[:100] or None,
        "amount": amount if isinstance(amount, (int, float)) else None,
        "currency": str(inner.get("currency", ""))[:3] or None,
        "event_type": str(data.get("event_type", ""))[:50] or None,
    }


def process_and_publish(
    raw_body: bytes,
    x_signature: Optional[str],
    tenant_id: str,
    webhook_secret: str,
    correlation_id: str,
    source: str,
    scenario: Optional[str] = None,
) -> dict:
    """run_pipeline + publish the outcome (decision or rejection) to the real-time event bus."""
    started = time.perf_counter()
    data_mode = resolve_data_mode(source)
    meta = {**_safe_payload_meta(raw_body), "source": source, "data_mode": data_mode.value}
    if scenario:
        meta["scenario"] = scenario
    try:
        result = run_pipeline(raw_body, x_signature, tenant_id, webhook_secret, correlation_id, data_mode,
                              provider=source)
    except HTTPException as exc:
        event = _rejection_summary(exc, meta, correlation_id)
        event["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        event_bus.publish(tenant_id, event)
        raise
    event = _event_summary(result, meta)
    event["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    event_bus.publish(tenant_id, event)
    return result


@router.post("/payment")
@limiter.limit(ingest_limit)
async def process_payment_webhook(
    request: Request,
    principal: Principal = Depends(require_roles(Role.INGEST)),
    webhook_secret: str = Depends(get_webhook_secret),
):
    tenant_id = principal.tenant_id
    correlation_id = getattr(request.state, "correlation_id", f"corr_{uuid.uuid4()}")
    raw_body = await request.body()
    result = process_and_publish(
        raw_body, request.headers.get("x-signature"), tenant_id, webhook_secret, correlation_id, source="api"
    )
    return JSONResponse(result)

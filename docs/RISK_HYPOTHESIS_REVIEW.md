# Risk hypothesis review (N-01..N-08)

Reviewed 2026-12-07 against commit `98bbc09`, served app `backend.api.app:app` (Dockerfile CMD).
`backend/app/*` is a legacy stack that the served app does not import; it was not reviewed.
Synthetic data only; no real credentials or external payment calls.

| ID | Hypothesis | Verdict | Evidence | Action |
|---|---|---|---|---|
| N-01 | Webhook authenticity, key rotation | Partly confirmed | HMAC-SHA-256 over the raw body before parsing, constant-time compare, missing signature rejected (`webhooks.py` `run_pipeline`, `razorpay.py`, `youpi.py`). Razorpay de-duplication used the unsigned `x-razorpay-event-id` header, so a captured body could be replayed with a new header. No secret rotation. | Fixed: de-dup on signed payment id + event. Rotation not done. |
| N-02 | Duplicate events, races | Confirmed | Event id was claimed before the decision was audited; a failure after the claim made the gateway retry a "duplicate", so the payment was never decided. The claim itself is atomic (Redis `SET NX` / locked dict). | Fixed: claim released on failure (`_claim_event`, `release_event`). |
| N-03 | Cross-merchant authorization | Not applicable | Every audit/case/live query is filtered by tenant; webhook `merchant_id` must equal the tenant. Tenant identity is a test-mode header and production auth returns 501 (no real auth yet, see README Limitations). | None |
| N-04 | Unsafe automated payment actions | Not applicable | No outbound payment calls on the served path; the AI advisory is not an input to the policy engine; analyst resolution only appends an audit record. | None |
| N-05 | Unverified precision/recall | Reproduced, scoped | TP 59 / FP 0 / TN 233 / FN 8 on 300 synthetic rows: recall 88.06% (95% CI 78.2–93.8%), precision 100% (93.9–100%). Scored with the legacy agent, not the served engine; labels come from the generator itself. | Scope note in `MODEL_EVALUATION.md` |
| N-06 | Sensitive data, audit integrity | Not applicable | Audit stores metadata only and is hash-chained; no payload/secret logging; no DB or `.env` tracked; the LLM sees only the /24 (IPv4) or /48 (IPv6) network (`llm/schemas.py` `_ip_network`). | None |
| N-07 | Threat-intel misuse | Not applicable | An IP match alone adds at most 60 points: forces REVIEW, cannot reach the 90 BLOCK threshold. Revoked tokens and learned IPs expire. Stale feeds are not flagged. | None |
| N-08 | Prompt injection in AI explanations | Not applicable | Customer free text never reaches the prompt; cited evidence ids are checked; the LLM cannot change the decision. | None |

Tests: `backend/tests/api/test_ingest_idempotency.py` (fails before the fixes, passes after). Full suite: 373 passed, 1 skipped.

# Baseline audit: Netvrio Risk Manager

Audited 2026-12-07 at commit `297230b`, branch `claude/project-thread-fip21e`
(github.com/sandysunny99/Netvrio-risk-manager). Served app: `backend.api.app:app`.
`backend/app/*` is a legacy stack the served app does not import. Tests: 373 passed, 1 skipped.
Earlier review: [RISK_HYPOTHESIS_REVIEW.md](RISK_HYPOTHESIS_REVIEW.md).

## What exists and works

| Area | Where | State |
|---|---|---|
| Signed ingress | `backend/api/routes/webhooks.py`, `razorpay.py`, `youpi.py`, `intel.py` | HMAC-SHA-256 over raw bytes, constant-time compare, strict schema, raw-PAN rejection, replay window |
| Idempotency | `backend/ingest/inbox.py` | SQL event inbox, UNIQUE `(provider, environment, tenant, event_id)`, body digest, quarantine; claim marked failed on error so retries are decided (P1) |
| Tenant scoping | `backend/api/dependencies.py`, `routes/audit.py`, `routes/live.py` | Every query filtered by tenant; tenant comes from a header in test mode only |
| Deterministic risk | `backend/risk/engine.py`, `risk/rules.py`, `policy/engine.py` | Additive rule score, policy thresholds (review 50, block 90) |
| ML second opinion | `backend/ml/` | LightGBM, trained on synthetic data; can escalate to review only |
| AI advisory | `backend/llm/` | Cites evidence IDs, cannot change the decision; IP cut to /24 |
| Audit | `backend/audit/audit_log.py` | SHA-256 hash-chained SQL ledger, metadata only |
| Live console | `frontend/`, `routes/live.py` (SSE) | Streams decided and rejected events per tenant |
| Payment actions | none on the served path | No outbound payment calls |

## NRM-01..NRM-17 against the code

| ID | Status | Evidence |
|---|---|---|
| NRM-01 Fake operational data | **Confirmed → labelled** ([DATA_MODES.md](DATA_MODES.md)); was: | `backend/realtime/generator.py` pushes synthetic events through the same pipeline, audit ledger and dashboard as real webhooks. Events carry a `source`, but there is no data-mode namespace and the audit summary mixes them. Gated by `NETVRIO_DEMO_MODE`. |
| NRM-02 Signature after parsing | Not present | Raw-body verification everywhere (see review). |
| NRM-03 Duplicates/races | **Partly fixed (P1)** | Dedup is now a SQL unique constraint in the durable inbox; a reused event id with a different body is quarantined, not processed. Still open: the live event bus is in-process (no outbox), so SSE subscribers on other workers miss events. |
| P1 Velocity across workers | **Fixed (P1)** | Velocity counters were per process and cleared all at 50k keys (a flood of new ids reset everyone). Now SQL-backed and shared outside test mode; memory mode evicts least-recently-used keys. |
| NRM-04 Out-of-order/missing events | **Confirmed** | No reconciliation or backfill against the Razorpay API. |
| NRM-05 Cross-merchant leakage | **Partly confirmed → API fixed** | Was: `ProductionTenantAuthProvider` returned 501, so only the self-asserted test header worked. Now: JWT/OIDC bearer auth, tenant from the token, per-route roles ([AUTH.md](AUTH.md)). Open: console sign-in, real IdP test. |
| NRM-06 Excessive credentials | Not applicable yet | The served path holds no provider API keys (only webhook secrets). Becomes relevant with NRM-04. |
| NRM-07 Currency/time | **Confirmed** | `WebhookPayload.data` is `Dict[str, Any]`; amounts are floats (Razorpay paise converted to float rupees in `razorpay.py`). |
| NRM-08 Unvalidated metrics | **Confirmed → served pipeline now benchmarked** ([SERVED_PIPELINE_EVALUATION.md](SERVED_PIPELINE_EVALUATION.md), still synthetic); was: | 88.06% / 100% come from the legacy agent on synthetic data; scoped in `MODEL_EVALUATION.md`. No real labels exist. |
| NRM-09 Missing input = low risk | **Confirmed → fixed** (missing amount forces REVIEW; [DATA_MODES.md](DATA_MODES.md)); was: | `normalize_risk_input` defaults amount to 0.0, velocity to 1, customer to "unknown" (`webhooks.py`). |
| NRM-10 Agent tool injection | Not applicable | The LLM has no tools. |
| NRM-11 Privacy/secrets | Not present | Metadata-only audit, PII masking, no secrets tracked. |
| NRM-12 Unsupported AI explanations | **Partly fixed (P2)** | Investigation agents must cite evidence ids; the Evidence Verification agent drops findings with missing, unknown, cross-tenant or future-dated citations before the disposition is formed ([AGENTIC_INVESTIGATION.md](AGENTIC_INVESTIGATION.md)). The per-payment LLM advisory text is still only checked for cited ids. |
| NRM-13 Unsafe automation | Not present | No mutation capability. |
| NRM-14 Decision lineage | **Fixed (P2)** | Each REVIEW/BLOCK decision opens a case linked to its audit id, with a timeline joining decision, investigation runs, approvals, notes and resolution. |
| NRM-15 Stale threat intel | **Fixed (P1)** | Live feeds carry a max age (`NETVRIO_TI_MAX_AGE_S`, default 48h). Matches from a source past it are flagged `stale` and their confidence is halved, so stale intel alone stays below the MEDIUM line. Source status shows `age_s` and `stale`; the static synthetic seed never goes stale. |
| NRM-16 Supply chain | **Confirmed** | `backend/requirements.txt` uses `>=` ranges, no pins or hashes. CI runs Bandit, pip-audit, Gitleaks. |
| NRM-17 Misleading outcomes | **Fixed (P2)** | Case outcome (`confirmed_fraud`, `legitimate`, `disputed`, `unknown`) is a separate label from the decision and the review status; the feedback agent only counts labelled outcomes. |

## Not verified

- No Razorpay API keys or live merchant data were used. Real-data gates 1–15 of the master prompt are **blocked** until an authorized test or live account is configured locally.
- Tazama, LangGraph, OPA and the third-party repositories named in the master prompt were not inspected; no code has been taken from them.
- Frontend was not audited beyond its data sources.

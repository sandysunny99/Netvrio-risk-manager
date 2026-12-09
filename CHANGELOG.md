# Changelog

All notable changes to the **Netvrio** project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] — 2026-12-07

### Added
- **Agentic investigation** (P2, `backend/cases/`, `backend/agents/`, [docs/AGENTIC_INVESTIGATION.md](docs/AGENTIC_INVESTIGATION.md)): REVIEW and BLOCK decisions open pseudonymized fraud cases with a timeline and a separate outcome label. Eight bounded, deterministic agents (transaction risk, behavioural, credential lifecycle, threat intel, fraud network, evidence verification, investigation, response) run with tool allow-lists, step budgets, timeouts, retries, checkpoints and full traces; a feedback agent proposes rule reviews from labelled outcomes. Agents never call a gateway; approvals are recorded, not executed.
- **Console redesign**: midnight palette with one violet accent, grouped navigation, and new Overview, Investigations, Agentic intelligence and Relationship graph pages (plain SVG graphs, no new dependencies).
- **3D and motion layer** (`frontend/src/motion.css`, `components/motion.tsx`, no new dependencies): tilting 3D panels, count-up figures, staggered page entrances, a perspective floor grid, isometric 3D decision columns on Overview, a 3D agent pipeline with trace replay (flow only on edges whose agents both completed), and a rotatable 3D relationship graph with depth layers per entity type. All motion stops under `prefers-reduced-motion`.
- In-memory SQLite stores (test/demo mode) now serialize sessions, so parallel requests no longer fail with 500s.

### Fixed
- **Lost decisions after a mid-pipeline failure** (`backend/api/routes/webhooks.py`, `backend/security/idempotency.py`): the event-id claim is released when processing fails after it, so a gateway retry is decided instead of being acknowledged as a duplicate and dropped.
- **Razorpay replay via an unsigned header** (`backend/api/routes/razorpay.py`): de-duplication now keys on the signed payment id + event name; `x-razorpay-event-id` is ignored. A non-object JSON body returns 400 instead of 500.

### Security
- **Velocity shared across workers** (`backend/realtime/velocity.py`): outside test mode customer velocity and dead-token reuse counters are stored in SQL (`NETVRIO_VELOCITY_DB_URL`, default the inbox DB), so several workers see one count instead of each seeing a fraction. Only SHA-256 digests of the ids are stored. The in-memory store now evicts least-recently-used keys instead of clearing every counter at 50,000 keys, which let anyone reset all velocity by sending many distinct customer ids.
- **Durable event inbox** (NRM-03, `backend/ingest/inbox.py`): every webhook is claimed in a SQL table with a UNIQUE `(provider, environment, tenant, event_id)` key and a SHA-256 digest of the payload (without `timestamp`; the body itself is not stored). An exact retry of a decided event is rejected as before; a reused event id with a different body is quarantined (409) and never processed; a failed attempt or an expired 300 s lease can be retried. This replaces Redis as the source of truth for de-duplication, so production no longer needs Redis to accept webhooks. Quarantined events are listed at `GET /audit/inbox/quarantine` (analyst/auditor, own tenant only).
- **Stale threat-intel flags** (NRM-15, `backend/threat_intel/store.py`): live feeds have a max age (`NETVRIO_TI_MAX_AGE_S`, default 48h). After it, matches are still reported but flagged `stale` and their confidence is halved, so a feed that has stopped refreshing cannot drive a block on its own. `GET /intel/status` shows `age_s`, `max_age_s` and `stale` per source, and the console shows a Stale tag.
- **Production API authentication** (`backend/auth/`, `backend/api/dependencies.py`): outside test mode every protected route requires a JWT bearer token (OIDC JWKS or a shared HS256 secret); issuer, audience, expiry, `iat` and `sub` are validated, the tenant comes from a token claim and the `x-tenant-id` header is ignored. Missing settings return 503 instead of the old 501 placeholder. Roles `analyst`, `auditor`, `ingest`, `policy_admin`, `admin` are enforced per route. See `docs/AUTH.md`.
- **Console sign-in** (`frontend/src/services/auth.ts`, `AuthGate.tsx`, `GET /auth/config`): OIDC authorization-code flow with PKCE, no new dependencies; access token in memory only; bearer token on every request; stream tickets with reconnect on expiry; CSP `connect-src` allows the issuer origin.
- **SSE stream tickets** (`POST /live/stream-ticket`): 60-second tickets replace the `?tenant=` query fallback outside test mode.
- **Gateway tenant binding fails closed**: Razorpay/YouPI webhooks return 503 outside test mode when `RAZORPAY_TENANT_ID` / `YOUPI_TENANT_ID` is unset, instead of defaulting to `tenant_123`; their status endpoints no longer reveal the tenant id in production.
- **Data-mode labels** (NRM-01, `backend/api/data_mode.py`): every decision carries a server-assigned `data_mode` (`live_observed`, `provider_test`, `test_fixture`) in its audit record, API response and live-feed event. `/audit` and `/audit/summary` accept a `data_mode` filter; the summary always returns `by_mode` and `mixed_modes`.
- **Missing inputs are unknown, not low risk** (NRM-09): a missing or invalid amount is no longer treated as 0; it adds an `insufficient_evidence` factor, lowers confidence, and the policy engine sends the event to REVIEW (`INSUFFICIENT_EVIDENCE`). Events without a customer id no longer share one "unknown" velocity window; a missing currency is no longer assumed to be USD.
- Analyst resolutions record the authenticated subject as `actor` instead of `demo_analyst`.

### Fixed
- **Low-confidence exposure reports blocked cards** (`backend/api/routes/webhooks.py`, `backend/threat_intel/exposure.py`): any exposure match, even a 0.2-confidence unverified sighting, revoked the token and blocked the payment. Only reports at or above `NETVRIO_EXPOSURE_TRUST_MIN` (default 0.8) now revoke or block; lower ones are evidence.

### Added
- **Served-pipeline benchmark** (`evaluation/evaluate_served_pipeline.py`, NRM-08): scores `run_pipeline` itself on the synthetic split, with and without the exposure feed. Results and limits in `docs/SERVED_PIPELINE_EVALUATION.md`.
- **Honeytokens** (`backend/security/honeytokens.py`): payments carrying a planted decoy token, fingerprint, card id or customer id are blocked with `HONEYTOKEN_TRIGGERED`; webhooks signed with a decoy secret are rejected and flagged as stage `honeytoken`.

### Documentation
- `docs/BASELINE_AUDIT.md`, `docs/MIGRATION_PLAN.md`: audit against NRM-01..NRM-17 and phased plan.
- `docs/RISK_HYPOTHESIS_REVIEW.md`: verdicts for risk hypotheses N-01..N-08 against the served pipeline.
- `docs/MODEL_EVALUATION.md`: scope note for the 88.06% / 100% figures (legacy agent, synthetic data, 95% CIs).

## [2.1.0] — 2026-08-27

### Added
- **OpenTelemetry Distributed Tracing** (`backend/app/core/telemetry.py`): Full span instrumentation for `risk.agent.evaluate`, `cti.lookup`, `razorpay.token.revoke`, and `audit.ledger.append` with optional OTLP export and local tracing fallback.
- **Multi-Tenant Row-Level Database Isolation** (`backend/app/models/entities.py`, `backend/app/core/database.py`): Strict `merchant_id` row-level scoping on audit events and risk assessments with automated SQLite migration helper.
- **Live Razorpay Webhook Receiver** (`backend/app/api/routes_webhook.py`): Real-time endpoint with HMAC-SHA256 signature verification and background task event routing (`payment.captured`, `payment.failed`, `payment.dispute.created`, `token.expired`).
- **SOC Evolution UI Redesign**:
  - `ThreatFeedPanel`: Real-time sliding threat intelligence feed sidebar.
  - `RiskHeatmap`: 10×10 interactive transaction matrix with dynamic forensic inspector.
  - `InvestigationTimeline`: Upgraded 8-phase vertical stepper with icons, expandable telemetry, and copyable SHA-256 block hashes.
  - Global Threat Level Bar in `Header`: Dynamic threat status with animated score transitions.
  - `CommandPalette` (`⌘K` / `Ctrl+K`): Instant fuzzy/substring search across cards, scenarios, alerts, and audit events.
  - `useKeyboardShortcuts`: Hotkeys for fast SOC terminal operations (`⌘K`, `⌘D`, `⌘R`, `1-4`, `?`, `ESC`).
- **CodeQL Automated SAST Workflow** (`.github/workflows/codeql.yml`): Continuous security analysis across Python and JavaScript/TypeScript codebases.
- **Test Coverage Gate**: Integrated `pytest-cov` automated coverage reporting and enforcement in CI pipeline.
- **Semantic Release Configuration** (`.releaserc.json`): Automated version lifecycle and release management.

---

## [2.0.0-rc3] — 2026-08-27

### Added
- **OmniSLM NLP Classifier Layer** (`backend/app/engines/nlp_classifier.py`): Optional Small Language Model integration for threat feed classification, DLP PII extraction, and audit log summarization with 100% graceful fallback. Core risk scoring remains completely deterministic.
- **Razorpay Sandbox API Integration** (`backend/app/services/razorpay_client.py`): Official Razorpay Python SDK integration supporting live test order creation and authentic HMAC-SHA256 webhook payload generation.
- **JWT & Role-Based Access Control (RBAC)** (`backend/app/core/auth.py`): Role hierarchy (`viewer` -> `operator` -> `admin`) with signed HS256 tokens and advisory bypass in `DRY_RUN`/demo mode.
- **Enterprise SOC Dark Mode Design Tokens** (`frontend/src/design/tokens.ts`): Unified typography (`JetBrains Mono` / `Inter`), glass-morphism elevations, and risk-semantic color tokens.
- **Interactive UI Components**:
  - `RiskGauge`: Radial score visualizer with policy decision badges.
  - `Skeleton` & `TableSkeleton`: Loading placeholders for tables and KPI cards.
  - `Pagination`: Modular pagination controls for the audit ledger.
  - Animated KPI counters via `react-countup`.
- **Toast Notification Engine** (`useToast` & `ToastContainer`): Accessible `role="alert"` toast notifications replacing all legacy browser dialogs.
- **Pill-Style Tab Navigation**: Multi-subsystem navigation with live indicators and reactive badge counters.

### Fixed
- **BUG-UI-01**: `CardRiskTable` now passes targeted card IDs to the agent investigation workflow rather than hardcoding static IDs.
- **BUG-UI-02**: `ZombieTokenAlerts` and Zombie Card Saver view conditionally render without empty container placeholders.
- **BUG-UI-03**: Replaced all native browser `alert()` invocations across scenarios with non-blocking toast notifications.
- **BUG-UI-04**: Added skeleton loaders across tab views during backend synchronization.
- **BUG-UI-05**: Added global API error interceptor listener in `api.ts` dispatching user-facing error toasts.
- **BUG-UI-06**: Tamper-evident Audit Ledger equipped with full client-side pagination UI.

### Security
- Reinforced HMAC-SHA256 verification and replay protection.
- Hardened `.dockerignore` to preserve frontend build context while protecting test datasets and secrets.
- Pinned Trivy security scanner to `aquasecurity/trivy-action@v0.36.0`.
- All base-layer Debian packages updated to `python:3.12-slim-bookworm`.

---

## [2.0.0-rc2] — 2026-08-26

### Added
- Real-time Server-Sent Events (SSE) stream (`/api/v1/stream/risk-events`).
- Free API integration bridges: `ip-api.com` geo-scoring, `HaveIBeenPwned` v3, `AbuseIPDB`, Upstash Redis rate-limiting, and Sentry error monitoring.
- PostgreSQL production migration framework via Alembic (`backend/alembic`).

### Fixed
- CORS wildcard replaced with strict `ALLOWED_ORIGINS` environment allowlist.
- Replaced all deprecated `datetime.utcnow()` references with timezone-aware `datetime.now(timezone.utc)`.
- CI parallel workflow with Bandit SAST, Ruff linter, and Docker build gates.

---

## [2.0.0-rc1] — 2026-08-25

### Added
- Two-layer risk architecture: Broad Risk Detection + Autonomous Policy Engine.
- 5 Golden Demo scenarios including Zombie Card Saver, Golden Compromise, and Policy Denial.
- Tamper-evident SHA-256 chained hash audit ledger.
- Cloudflare edge security normalization and bot score classification.

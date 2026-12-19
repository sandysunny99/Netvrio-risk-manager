# Netvrio
Real-time AI payment risk & security console.

Every payment event — synthetic traffic or a real **Razorpay test-mode webhook** — streams through one
protected pipeline and lands on a live operations dashboard within milliseconds:

```mermaid
flowchart LR
    subgraph ingress["Ingress security"]
        A[HMAC signature] --> B[Strict schema] --> C[Tenant binding] --> D[Raw-PAN guard] --> E[Replay window] --> F[Idempotency]
    end
    subgraph analysis["Analysis"]
        G[Deterministic risk<br/>observed velocity] --> H[Zombie Card Saver]
        H --> I[AI advisory<br/>advisory only]
        H --> M[LightGBM second opinion<br/>can only escalate to review]
    end
    subgraph decision["Decision"]
        P{Deterministic<br/>policy engine}
        P --> L[(SHA-256 hash-chained<br/>audit ledger)]
        P --> S[Live SSE stream]
        P --> Q[Analyst review queue]
    end
    F --> G
    I -. cites evidence IDs .-> P
    M -.-> P
```

| Status | Prototype · E3 (integration-tested) |
|---|---|
| Local verification, 17 Dec 2026 | 468 backend tests passed, 1 live Razorpay test skipped. All 39 frontend tests and the production bundle build passed. |
| Data | Synthetic traffic and Razorpay test mode only; no real cardholder data |
| Not verified yet | A live identity provider, live AI providers, multi-worker deployment, real-world detection rates |

## What you see

| Page | What it does |
|---|---|
| **Live operations** (`/`) | Review queue with working Approve / Decline (hash-chained), live SSE event stream with filters and a per-event pipeline trace, status strip, and charts that each answer one question. |
| **Threat intelligence** (`/threats`) | Indicator sources and their health, learned revocations, card exposure reports, recent matches. |
| **Audit ledger** (`/ledger`) | Tenant-isolated, metadata-only records, analyst resolutions, incremental and full hash-chain verification. |
| **Integrations** (`/integrations`) | Razorpay and YouPI-PG webhook setup and delivery counters, synthetic traffic controls, AI provider health, measured platform status. |

Press **Ctrl/⌘K** anywhere for the command palette (navigate, open an audit ID, verify the ledger, refresh feeds, start/stop traffic).
Design direction and the anti-slop delivery gate: [DESIGN.md](DESIGN.md). Full audit: [docs/AUDIT_REPORT.md](docs/AUDIT_REPORT.md).

## Key capabilities
1. **One pipeline for everything** — `run_pipeline()` in `backend/api/routes/webhooks.py` is used by the webhook API, the live generator and the Razorpay adapter.
2. **Real-time stream** — in-process, tenant-scoped event bus (`backend/realtime/bus.py`) pushed to the browser over SSE (`GET /live/events`).
3. **Observed behaviour** — customer velocity and dead-token reuse are computed from accepted traffic with sliding windows (`backend/realtime/velocity.py`), not taken on trust from the caller. Outside test mode the counters live in SQL, so all workers share them (`NETVRIO_VELOCITY_BACKEND=memory|sql`).
4. **Zombie Card Saver** — detects reuse of expired/replaced or compromised credentials and recommends step-up or revocation; token revocation in the legacy service is gated by the PolicyEngine (R-001).
5. **Razorpay adapter** — verifies `X-Razorpay-Signature`, drops card details/e-mail/phone, pseudonymizes customers, converts paise → rupees, de-duplicates retries on the signed payment id + event name (the `x-razorpay-event-id` header is not signed, so it is not trusted).
6. **AI advisory with deterministic authority** — LLM output must cite trusted evidence IDs and can never override the policy engine; with no provider configured the pipeline fails safe.
7. **Tamper-evident audit** — every decision and analyst resolution is appended to a SHA-256 hash chain (incremental check on reads, full re-hash on demand).
8. **Threat intelligence** — local indicator store (synthetic seed, opt-in Tor exit list and Spamhaus DROP), safe parsing, fail-static refresh; revocations learned from Zombie Card Saver are enforced on the next use.
9. **Card exposure monitoring** — an isolated [OnionClaw](https://github.com/jacobjandon/onionclaw) collector plus `scripts/onionclaw_exposure_adapter.py` reports leaked cards as keyed fingerprints only; Netvrio revokes linked tokens and blocks exposed cards.
10. **YouPI-PG (UPI)** — adapter for the self-hosted [YouPI-PG](https://github.com/youpi-pg/YouPI-PG) gateway (experimental, not NPCI/bank approved): V1/V2 signatures, delivery-id de-duplication, unreconciled payments flagged.
11. **ML second opinion** — LightGBM with per-decision TreeSHAP reasons. Layered as rules first, model second: the model can only send an otherwise allowed payment to human review. Trained on a scenario simulator (`python -m backend.ml.train`); the model card in `backend/ml/model/` records metrics and why the bundled evaluation set is not used for training.
12. **PII masking** — [Presidio](https://github.com/data-privacy-stack/presidio) masks cards, UPI IDs, Indian mobile numbers, Aadhaar, PAN, e-mail and IPs in customer free text before evidence, audit, the stream or any LLM; regex fallback when Presidio is not installed (`backend/requirements-privacy.txt`).
13. **Abuse and supply-chain controls** — per-client rate limits on ingest endpoints; Bandit, pip-audit and Gitleaks in CI. WAF, CrowdSec and OpenBao guidance: [docs/EDGE_SECURITY.md](docs/EDGE_SECURITY.md).
14. **Honeytokens** — decoy card tokens, fingerprints or customer ids (configured as SHA-256 hashes) planted in data stores; a payment carrying one is blocked with `HONEYTOKEN_TRIGGERED` and flagged on the live feed, and a webhook signed with a decoy secret is rejected as `honeytoken`. See `backend/security/honeytokens.py`.

## Run it

```bash
pip install -r backend/requirements.txt
```

```bash
cd frontend && npm install && npm run build && cd ..
```

Start the API (it also serves the built dashboard on http://localhost:8000). PowerShell:

```powershell
$env:NETVRIO_ENV="test"; $env:NETVRIO_DEMO_MODE="true"; $env:NETVRIO_LIVE_AUTOSTART="true"; $env:OTEL_EXPORTER_MODE="none"
python -m uvicorn backend.api.app:app --port 8000
```

bash:

```bash
NETVRIO_ENV=test NETVRIO_DEMO_MODE=true NETVRIO_LIVE_AUTOSTART=true OTEL_EXPORTER_MODE=none python -m uvicorn backend.api.app:app --port 8000
```

For frontend hot reload run `npm run dev` in `frontend/` (http://localhost:5173 talks to the API on :8000).

Or with Docker Compose (single container, synthetic traffic on loopback):

```bash
docker compose up --build
```

### Connect Razorpay (test mode)
1. Set `RAZORPAY_WEBHOOK_SECRET` (and optionally `RAZORPAY_TENANT_ID`, default `tenant_123`).
2. Razorpay Dashboard → Test Mode → Settings → Webhooks → add `https://<your-host>/integrations/razorpay/webhook`
   (use a tunnel such as ngrok or cloudflared for localhost) with the same secret.
3. Subscribe to `payment.authorized`, `payment.captured`, `payment.failed` and make a test payment — it appears on Live Operations instantly.

### Card exposure monitoring (OnionClaw)
Run OnionClaw on a separate, legally approved collector host (it needs Tor). Then:

```bash
FINGERPRINT_HMAC_SECRET=<hex> EXPOSURE_FEED_SECRET=<secret> python scripts/onionclaw_exposure_adapter.py onionclaw_results.json --post https://<api>/intel/exposures
```

Card numbers never leave the adapter. To rehearse against a running demo API: `python scripts/demo_exposure_drill.py` (same two secrets).

### Connect YouPI-PG (UPI): the primary payment source
Set `YOUPI_WEBHOOK_SECRET` (optionally `YOUPI_REQUIRE_V2=true`, `YOUPI_TENANT_ID`) and point the YouPI merchant webhook at `/integrations/youpi/webhook`.

### Configuration

| Variable | Purpose |
|---|---|
| `NETVRIO_ENV` | `test` enables the demo tenant header (`x-tenant-id`). **Unset means production** (fail closed): header auth and the dummy webhook secret are refused. |
| `NETVRIO_JWT_ISSUER` / `NETVRIO_JWT_AUDIENCE` | Required outside test mode. Every API call needs `Authorization: Bearer <JWT>`; signature, `iss`, `aud`, `exp`, `iat` and `sub` are checked, and the tenant comes from the token. Missing settings return 503. See [docs/AUTH.md](docs/AUTH.md). |
| `NETVRIO_JWT_JWKS_URL` or `NETVRIO_JWT_HS256_SECRET` | Exactly one: an OIDC provider's HTTPS JWKS endpoint (RS/ES/PS algorithms, e.g. Keycloak), or a shared secret of at least 32 bytes. |
| `NETVRIO_JWT_TENANT_CLAIM` / `NETVRIO_JWT_ROLES_CLAIM` | Claim names (defaults `tenant_id`, `roles`; dotted paths such as `realm_access.roles` work). Roles: `analyst`, `auditor`, `policy_admin`, `ingest`, `admin`. |
| `NETVRIO_OIDC_CLIENT_ID` / `NETVRIO_OIDC_SCOPE` | Console sign-in (OIDC authorization code + PKCE, public client) against `NETVRIO_JWT_ISSUER`. Without the client id, production shows "Sign-in is not configured". |
| `NETVRIO_STREAM_TICKET_SECRET` | Key for the 60-second SSE stream tickets; set it when running more than one API instance. |
| `NETVRIO_DEMO_MODE` | `true` enables the synthetic traffic generator and demo signer. |
| `NETVRIO_LIVE_AUTOSTART` | `true` starts synthetic traffic at boot. |
| `WEBHOOK_SECRET` | Internal webhook HMAC secret (a dummy is used only when `NETVRIO_ENV=test`). |
| `RAZORPAY_WEBHOOK_SECRET` / `RAZORPAY_TENANT_ID` | Razorpay adapter. Outside test mode a missing tenant id returns 503 instead of filing events under the demo tenant. |
| `YOUPI_WEBHOOK_SECRET` / `YOUPI_REQUIRE_V2` / `YOUPI_TENANT_ID` | YouPI-PG adapter (same tenant rule). |
| `RAZORPAY_MODE` / `YOUPI_MODE` / `NETVRIO_INGEST_DATA_MODE` | Data-mode labels ([docs/DATA_MODES.md](docs/DATA_MODES.md)). Gateways default to `test` (labelled `provider_test`); set `live` only for a live account. Direct ingestion is `test_fixture` in test mode, otherwise `NETVRIO_INGEST_DATA_MODE` (default `live_observed`). |
| `EXPOSURE_FEED_SECRET` / `FINGERPRINT_HMAC_SECRET` | Card exposure ingestion and the shared card-fingerprint key. |
| `NETVRIO_LLM_CHAIN` / `NETVRIO_LLM_SCOPE` / `NETVRIO_LLM_MAX_PER_MIN` | AI provider order (Groq, Cloudflare, Gemini, NVIDIA, Hugging Face, Grok), which payments get an AI note (`flagged` or `all`) and the per-minute call budget. Keys: `GROQ_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`/`CLOUDFLARE_API_TOKEN`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `HF_API_KEY`/`HF_TOKEN`, `GROK_API_KEY`. |
| `ABUSE_CH_AUTH_KEY` / `OTX_API_KEY` | abuse.ch ThreatFox and AlienVault OTX feeds (Feodo Tracker, Spamhaus DROP and Tor need no key). |
| `NETVRIO_ML_ESCALATE` / `NETVRIO_ML_THRESHOLD` | Let the model send ALLOW decisions to review (off by default; on in Docker demo) and the score threshold (0.8). |
| `NETVRIO_EXPOSURE_TRUST_MIN` | Minimum exposure-report confidence treated as a confirmed compromise (default `0.8`); lower reports are evidence only. |
| `NETVRIO_PII_ENGINE` | `auto` (Presidio if installed), `presidio` or `regex`. |
| `NETVRIO_RATE_LIMIT` / `RATE_LIMIT_STORAGE_URI` | Ingest rate limit per client (default `300/minute`) and its storage (`memory://` or `redis://...`). |
| `NETVRIO_TI_LIVE_FEEDS` / `NETVRIO_TI_REFRESH_S` | Download Tor exit / Spamhaus DROP lists (off by default) and refresh interval. |
| `AUDIT_DB_URL` | Ledger database, also the default production inbox, case and velocity store. Accepts SQLite and PostgreSQL. |
| `CORS_ALLOWED_ORIGINS` | Comma-separated. Defaults to Vite dev origins outside production. |
| `OTEL_EXPORTER_MODE` | `console` (default) prints spans. `none` silences them. |

### Hosting with the Docker image

The image defaults to production authentication. Only the local Compose demo opts into header authentication and synthetic traffic. Keep one worker for the live stream and tickets.

The Render Blueprint keeps existing resource names. **Before syncing an existing service**, set `NETVRIO_JWT_ISSUER`, `NETVRIO_JWT_AUDIENCE`, `NETVRIO_JWT_JWKS_URL` and `NETVRIO_OIDC_CLIENT_ID` in its environment. [Render skips these manual values during Blueprint updates](https://render.com/docs/blueprint-spec#prompting-for-secret-values). Use the provider's HTTPS issuer and JWKS endpoint, remove any conflicting `NETVRIO_JWT_HS256_SECRET` and register the public console's `/signin/callback` URL. Provision the generated `WEBHOOK_SECRET` to the internal event sender securely. Check that no old demo overrides remain.

Render checks `GET /health/oidc` for production sign-in readiness. Incomplete or conflicting settings return 503. A 200 confirms only the local configuration. Verify an actual sign-in, callback and tenant-scoped request in staging. Keep header-based demos on the loopback-only Compose service. The separate `GET /health` liveness endpoint remains available for API-only deployments.

Back up any existing ledger before switching to `AUDIT_DB_URL`. Changing the connection does not migrate SQLite history. Verify sign-in, tenant claims, persistence across restarts and full chain verification in staging. A successful `/health` response only proves that the HTTP process is running.

## API

| Endpoint | |
|---|---|
| `POST /webhooks/payment` | Signed (`x-signature`) payment event → decision |
| `POST /integrations/razorpay/webhook` | Razorpay webhook (`X-Razorpay-Signature`) |
| `POST /integrations/youpi/webhook` | YouPI-PG webhook (`X-Gateway-Signature`, `-V2`) |
| `POST /intel/exposures` · `GET /intel/exposures` | Signed card-exposure fingerprints · summary |
| `GET /intel/status` · `GET /intel/matches` · `POST /intel/refresh` | Threat-intel sources, matches, feed refresh (demo mode) |
| `POST /audit/{id}/resolution` · `GET /audit/verify` | Analyst Approve/Decline of a REVIEW · full chain re-hash |
| `GET /live/events?tenant=` | SSE stream of decisions/rejections |
| `GET /live/snapshot` · `GET/POST /live/generator` | Recent events · synthetic traffic control (demo mode) |
| `GET /audit` · `GET /audit/summary` · `GET /audit/{id}` | Tenant-scoped audit metadata |
| `GET /health` · `GET /health/providers` · `GET /integrations/razorpay/status` | Health |

## Repository layout

| Path | Role |
|---|---|
| `backend/api/` | **The served application** (`backend.api.app:app`, used by the Dockerfile): webhook ingress, Razorpay and YouPI-PG adapters, live SSE stream, audit and threat-intel routes. |
| `backend/security/` | Ingress controls used by the served pipeline: HMAC verification, replay window, idempotency store, tenant binding, PII scrubbing, honeytokens. |
| `backend/risk/`, `backend/policy/`, `backend/llm/`, `backend/ml/` | Deterministic risk engine and Zombie Card Saver, policy engine, LLM advisory layer (evidence-cited, cannot override policy), LightGBM second opinion. |
| `backend/audit/` | SHA-256 hash-chained audit ledger (SQLAlchemy); a unique index on `previous_hash` prevents a forked chain. |
| `backend/app/` | **Legacy service**, kept for its tests and evaluation harness: JWT/RBAC authentication and merchant-scoped case management. Not mounted by the served app. |
| `frontend/` | React + TypeScript dashboard (Vite). |
| `scripts/` | Seeding, smoke tests, evaluation and release gates used by CI. |
| `docs/` | Design and security documents; superseded status reports are in `docs/archive/`. |

## Tests

```bash
python -m pytest backend/tests -q
```

```bash
cd frontend && npx vitest run
```

* **Backend:** 464 passed / 1 skipped on a fresh clone (10 December 2026, commit `a29d79d`; the skip is the live Razorpay order test, which needs real keys). CI enforces a 75% coverage floor
* **Supply chain:** pip-audit no known vulnerabilities; Bandit 0 medium+ findings
* **Frontend:** 24 passed; `tsc` strict + production build pass
* **Smoke test:** `python scripts/demo_smoke_test.py` against a running API — 8/8

## Limitations
This is a prototype. The API validates JWT bearer tokens outside test mode, but it has **not been tested against a
live identity provider**. The console signs in with OIDC + PKCE outside test mode (no refresh tokens yet). The event bus and
behavioural windows are in-process (single worker), the audit ledger uses SQLite, and live AI providers are
**not verified**. Synthetic traffic and Razorpay test mode only — no real cardholder data.

The 88.06% recall / 100% precision figures quoted in `docs/` come from a synthetic benchmark scored with the
legacy `backend/app` agent, not the served pipeline; see the scope note in
[docs/MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md). On the same synthetic split, the **served** pipeline flags
73–90% of the fraud scenarios at 47–52% precision and a 24% false-positive rate
([docs/SERVED_PIPELINE_EVALUATION.md](docs/SERVED_PIPELINE_EVALUATION.md)). Neither is a real-world detection rate. The latest security review of the served pipeline is in
[docs/RISK_HYPOTHESIS_REVIEW.md](docs/RISK_HYPOTHESIS_REVIEW.md).

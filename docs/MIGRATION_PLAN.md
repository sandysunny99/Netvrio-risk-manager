# Migration plan: agentic Netvrio

Proposed 2026-12-07. Builds on [BASELINE_AUDIT.md](archive/BASELINE_AUDIT.md). Incremental: the current FastAPI
app, SQL audit ledger and React console stay; each phase is a separate PR with tests. No live payment
writes in any phase. Nothing here is implemented yet.

## P0: honest data and real access control

1. **Data modes** (NRM-01). Add `data_mode` (`live_observed`, `provider_test`, `test_fixture`) to every
   event, audit record and SSE message, set server-side from the ingress route and configured credentials.
   The generator writes `test_fixture` only; dashboard KPIs filter by mode and never mix them. Empty states
   say "not connected" / "no records".
2. **Missing data is unknown** (NRM-09). Remove the 0.0 / 1 / "unknown" defaults; missing inputs produce an
   `insufficient_evidence` factor that forces review instead of a low score.
3. **Money as integer minor units** (NRM-07). Typed `amount_minor: int` + ISO currency in the payload
   schema; Razorpay paise stay integers.
4. **Authentication** (NRM-05). Replace the 501 placeholder with API-key or JWT auth that derives the tenant
   server-side (PyJWT is already a dependency). Roles: analyst, policy admin, auditor.
5. **Pinned dependencies** (NRM-16). Lock `backend/requirements.txt` with exact versions and hashes.

## P1: real provider data

6. **Read-only Razorpay connector** (NRM-04, NRM-06). Fetch payments for a bounded time range with
   documented pagination and checkpoints; reconcile webhook state against fetched state. Keys come from env
   or the OS keyring, live only in the connector, and the connector exposes read methods only.
7. **Durable inbox** (NRM-03). SQL table with a unique `(provider, environment, tenant, event_id)` key and a
   body digest; conflicting bodies for one id are quarantined. Replaces Redis as the source of truth.
8. **Stale intel flags** (NRM-15). Per-source freshness on matches; stale feeds are shown and down-weighted.

## P2: bounded agentic investigation

9. **Cases** (NRM-14, NRM-17). Case table with states (open → under_review → resolved) and a separate
   outcome label (confirmed fraud / legitimate / disputed / unknown).
10. **Investigation agent**. Analyst-triggered, asynchronous, never on the payment path. Starts as one
    supervisor with typed read-only tools (`get_payment_summary`, `get_history`, `get_feature_snapshot`,
    `get_case_evidence`) through a broker that takes the tenant from the authenticated case. Framework
    choice (LangGraph vs. the existing LLM chain) decided after a spike; new dependency needs approval.
11. **Evidence verifier** (NRM-12). Deterministic check that every claim in a report cites an existing
    evidence record; unsupported reports keep the case unresolved.

## P3: evaluation on real labels

12. Chronological evaluation only once authorized historical data with verified labels exists; until then
    the dashboard says "fraud performance not evaluated".

## Blocked on you

- Real-data gates need a Razorpay **test-mode** account (and later live, read-only) configured locally via
  env vars. Never paste keys into chat.
- New dependencies (LangGraph, OPA, River, etc.) need your approval per your rules.

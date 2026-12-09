# Data modes and missing inputs

Fixes for NRM-01 and NRM-09 in [BASELINE_AUDIT.md](BASELINE_AUDIT.md).

## Data modes (NRM-01)

Every decision gets one label. The server assigns it from the ingress route and configuration
(`backend/api/data_mode.py`). The payload cannot set it: the webhook schema refuses extra fields.

| Label | Meaning | Assigned when |
|---|---|---|
| `live_observed` | A real payment from a live source | `RAZORPAY_MODE=live` / `YOUPI_MODE=live` for gateway webhooks, or direct ingestion outside test mode (`NETVRIO_INGEST_DATA_MODE`, default `live_observed`) |
| `provider_test` | A gateway's own test or sandbox event | Gateway webhooks while `RAZORPAY_MODE` / `YOUPI_MODE` is unset or `test` (the default) |
| `test_fixture` | Synthetic data | The demo traffic generator (always), and direct ingestion while `NETVRIO_ENV=test` |
| `unlabelled` | Written before labels existed | Read-side only, for older ledger rows |

The label is stored in the hash-chained audit record. It also appears on the API response and the
live-feed event, and in the console's feed row and event drawer.

Reading metrics:
- `GET /audit/summary` always returns `by_mode` counts. With `?data_mode=<label>`, the totals, decision
  counts, zombie count and average score cover that label only. Without it they cover every label, and
  `mixed_modes: true` says when that mixes sources.
- `GET /audit?data_mode=<label>` lists one label.
- A real-data figure has to come from `data_mode=live_observed`. Until a live source is connected, that
  count is 0, and it should be reported as "no observed data", not as a rate.

Limitations: a gateway's label comes from what the operator declares, not from the event. YouPI has no
sandbox, so real ₹1 test payments to yourself should run with `YOUPI_MODE=live`. Honeytoken hits use the
mode of the route they arrived on.

## Missing inputs are unknown (NRM-09)

Before this change, a missing amount scored as `0.0`, a missing velocity as `1`, a missing customer as the
shared id `"unknown"`, and a missing currency as `USD`. A payment with no amount could be auto-allowed.

Now:
- **Amount** (missing, non-numeric, negative or boolean): the amount rules cannot run. The risk assessment
  lists `missing_inputs: ["amount"]`, adds an `insufficient_evidence` factor (score 0) and drops
  confidence to 0.5. The policy engine turns an ALLOW into REVIEW with reason `INSUFFICIENT_EVIDENCE`. It
  never relaxes a REVIEW or BLOCK (`REQUIRED_INPUTS` in `backend/policy/engine.py`).
- **Customer id**: listed as missing. Velocity is not tracked for that event, so customers without ids no
  longer share one window and set off each other's velocity alerts. This alone does not force review,
  because many gateway events carry no customer.
- **Velocity hint**: a missing or invalid hint is 0. The behaviour tracker's observed count still applies.
- **Currency**: left empty instead of assumed USD.

Missing inputs are stored in the audit record and shown in the event drawer.

Tests: `backend/tests/api/test_data_modes_missing_inputs.py`.

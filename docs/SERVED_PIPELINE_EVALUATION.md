# Served-pipeline evaluation (synthetic benchmark)

Fixes NRM-08 in [BASELINE_AUDIT.md](BASELINE_AUDIT.md). The 88.06% recall / 100% precision quoted in
[MODEL_EVALUATION.md](MODEL_EVALUATION.md) came from the legacy `backend/app` agent. This page scores
the pipeline the API actually serves.

**These are not fraud-detection rates.** `evaluation/generate_dataset.py` (seed 42) wrote both the data
and its labels, using one author's scenario rules, so the benchmark mostly checks whether the served
rules agree with those scenarios. No real or anonymised transactions with verified outcomes have been
evaluated. Until they are, the honest real-world figure is "not measured".

## How it is run

```bash
python -I evaluation/evaluate_served_pipeline.py                          # test split → evaluation/served_pipeline_report.json
python -I evaluation/evaluate_served_pipeline.py --split validation.jsonl --out evaluation/served_pipeline_report_validation.json
```

- Each record is signed and passed to `backend.api.routes.webhooks.run_pipeline`, which runs the same
  HMAC, schema, replay, idempotency, risk, Zombie Card Saver, ML, policy and audit steps as
  `POST /webhooks/payment`. Nothing is re-implemented.
- The run is offline: test mode, a temporary audit DB, and no AI provider calls. The AI note is advisory
  and never changes the decision.
- Fields mapped from the dataset: amount, currency, customer, `velocity_10m` as the `velocity_1h` hint (a
  lower bound), `card_expired` as lifecycle `EXPIRED`, country, customer country, token age, new device
  and failed attempts. Each card gets a deterministic token and `fp_` fingerprint.
- Two configurations:
  - **payload only**: only what a gateway webhook carries.
  - **payload + exposure feed**: before scoring, the records' `card_exposed` fingerprints are reported to
    the exposure store with their `exposure_confidence`. This simulates the card-exposure collector
    (`POST /intel/exposures`).
- Two operating points:
  - **review or block**: any non-ALLOW decision counts as flagged.
  - **block only**.
- ML escalation is off, which is the served default (`NETVRIO_ML_ESCALATE`).

## Results (2026-12-09, test split, 300 records: 67 fraud, 233 legitimate, sha256 `76a26e7c…`)

| Configuration | Operating point | TP | FP | TN | FN | Precision | Recall | FPR |
|---|---|---|---|---|---|---|---|---|
| Payload only | review or block | 49 | 56 | 177 | 18 | 46.7% | 73.1% | 24.0% |
| Payload only | block only | 0 | 0 | 233 | 67 | – | 0% | 0% |
| Payload + exposure feed | review or block | 60 | 56 | 177 | 7 | 51.7% | 89.6% | 24.0% |
| Payload + exposure feed | block only | 42 | 0 | 233 | 25 | 100% | 62.7% | 0% |

Validation split (300 records: 81 fraud, 219 legitimate), payload + exposure feed:

| Operating point | Precision | Recall | FPR |
|---|---|---|---|
| Review or block | 64.8% | 86.4% | 17.4% |
| Block only | 100% | 65.4% | 0% |

The median pipeline latency was about 3 ms per event (p95 under 4 ms), in process, on one CPU, without
network or AI calls. Full numbers are in `evaluation/served_pipeline_report*.json`.

## What the benchmark found

1. **Every exposure report blocked the card, whatever its confidence (fixed in this change).** The exposure
   check set `trusted_compromise_assertion` for any match, so a 0.15 to 0.35 "unverified paste" sighting
   revoked the token and blocked the payment. Before the fix, the test split with the exposure feed had 53
   of 233 legitimate payments blocked, 109 false positives at review-or-block (precision 38.1%, FPR 46.8%),
   and block-only precision of 50%.

   Now only reports at or above `NETVRIO_EXPOSURE_TRUST_MIN` (default 0.8) count as a compromise, both
   inline and for proactive token revocation. Lower ones stay visible as evidence and feed the ML score.

   The 0.8 default rests on policy (an unverified sighting is not a confirmed compromise), not on tuning
   to this test set. On this generator, legitimate sightings are drawn from 0.15 to 0.35 and fraud from
   0.6 to 0.99, so the clean separation is partly by construction.
2. **A single rule sends 24% of legitimate payments to review.** Any amount over ₹10,000 scores 50,
   which is exactly the review threshold. That accounts for all 56 false positives in both
   configurations. This is a policy choice, not a bug, and it is left unchanged here. Retuning it on
   synthetic data would just fit the generator.
3. **Without the exposure feed, nothing is blocked.** Velocity scores 30 and amounts over ₹10,000 score
   50. Only amounts over ₹100,000 or threat-intel IP matches reach the block threshold of 90. Zombie
   tokens go to step-up (REVIEW) unless they are reused 10 or more times.
4. All 18 frauds missed with payload only are under ₹10,000 on an exposed card, and 16 of them have more
   than 5 attempts. High velocity scores 30, which is below the review threshold of 50 when it is the only
   factor. The ML second opinion would flag some of them, but escalation is off by default.

## Not measured

- Real or anonymised transaction data, chronological splits, calibration, or a cost-weighted loss.
- Live AI-provider behaviour (it is advisory and does not change decisions).
- Throughput under concurrency, and the durable inbox under multi-worker load.

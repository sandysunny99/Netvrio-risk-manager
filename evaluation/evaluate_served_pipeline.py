"""Score the SERVED decision path on the synthetic evaluation split (NRM-08).

Every record goes through `backend.api.routes.webhooks.run_pipeline`: the same signature, schema,
replay, idempotency, risk, zombie, ML, policy and audit steps the live webhook uses. Nothing is
re-implemented here. The legacy `backend/app` agent scored by `scripts/run_final_evaluation.py` is
not involved.

The data is SYNTHETIC: `evaluation/generate_dataset.py` writes it, and the same scenario rules write
its labels. These numbers say how the served rules behave on those scenarios. They are not a fraud
detection rate and must not be presented as one.

Usage:  python -I evaluation/evaluate_served_pipeline.py [--split test.jsonl] [--out evaluation/served_pipeline_report.json]
"""
import argparse
from collections import Counter
import hashlib
import hmac
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

# Isolated, offline run: test mode (in-memory idempotency), a throwaway audit DB, no AI calls, no spans.
_TMP = tempfile.mkdtemp(prefix="netvrio_eval_")
os.environ.update({
    "NETVRIO_ENV": "test",
    "AUDIT_DB_URL": f"sqlite:///{_TMP}/audit.db",
    "NETVRIO_LLM_CHAIN": "none",
    "NETVRIO_LLM_SCOPE": "flagged",
    "OTEL_EXPORTER_MODE": "none",
    "NETVRIO_RATE_LIMIT": "1000000/minute",
})

from backend.api.routes import webhooks  # noqa: E402
from backend.threat_intel.exposure import exposure_store, exposure_trust_min  # noqa: E402

SECRET = "eval_webhook_secret"
FLAGGED = {"REVIEW", "BLOCK", "QUARANTINE"}


def to_payload(rec: dict, tenant: str) -> dict:
    """Map an evaluation record onto the webhook schema, using only fields the served path reads."""
    fp = "fp_" + rec["card_fingerprint"][:16]
    return {
        "event_id": f"{rec['transaction_id']}_{uuid.uuid4().hex[:6]}",
        "merchant_id": tenant,
        "timestamp": int(time.time()),
        "token": "tok_" + rec["card_fingerprint"][:20],
        "fingerprint": fp,
        "data": {
            "amount": rec["amount"],
            "currency": rec.get("currency"),
            "customer_id": rec["customer_id"],
            # The dataset counts attempts in 10 minutes; a 10-minute count is a lower bound for 1 hour.
            "velocity_1h": rec["velocity_10m"],
            "card_lifecycle": "EXPIRED" if rec["card_expired"] else "ACTIVE",
            "country": rec["country"],
            "customer_country": rec["customer_country"],
            "token_age_days": rec["token_age_days"],
            "device_new": rec["device_new"],
            "failed_attempts": rec["failed_attempts_count"],
        },
    }


def metrics(pairs) -> dict:
    tp = sum(1 for y, p in pairs if y and p)
    fp = sum(1 for y, p in pairs if not y and p)
    tn = sum(1 for y, p in pairs if not y and not p)
    fn = sum(1 for y, p in pairs if y and not p)

    def ratio(a, b):
        return round(a / b, 4) if b else None

    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision and recall else 0.0
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision, "recall": recall, "f1": f1,
            "false_positive_rate": ratio(fp, fp + tn), "false_negative_rate": ratio(fn, fn + tp)}


def run(records, exposure_feed: bool) -> dict:
    tenant = f"eval_{'feed' if exposure_feed else 'payload'}_{uuid.uuid4().hex[:6]}"
    exposure_store._exposed.clear()
    if exposure_feed:
        # Simulates the exposure collector having reported these fingerprints before the payments.
        exposure_store.report(
            [{"fingerprint": "fp_" + r["card_fingerprint"][:16], "confidence": r["exposure_confidence"],
              "reference": r["exposure_source"]} for r in records if r["card_exposed"]],
            source="evaluation_fixture",
        )
    rows, latencies, errors = [], [], Counter()
    for rec in records:
        body = json.dumps(to_payload(rec, tenant)).encode()
        sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        started = time.perf_counter()
        try:
            result = webhooks.run_pipeline(body, sig, tenant, SECRET, f"corr_{uuid.uuid4().hex[:8]}",
                                           webhooks.DataMode.TEST_FIXTURE)
        except Exception as exc:  # noqa: BLE001 - a rejected record is counted, not hidden
            errors[type(exc).__name__ + ":" + str(getattr(exc, "detail", ""))[:40]] += 1
            continue
        latencies.append((time.perf_counter() - started) * 1000)
        decision = result["decision"]
        rows.append((bool(rec["label"]), str(getattr(decision, "value", decision)), result["risk_assessment"]["risk_score"]))

    flagged = metrics([(y, d in FLAGGED) for y, d, _ in rows])
    blocked = metrics([(y, d == "BLOCK") for y, d, _ in rows])
    return {
        "configuration": "payload + exposure feed" if exposure_feed else "payload only",
        "scored": len(rows),
        "rejected_by_pipeline": dict(errors),
        "decisions": dict(Counter(d for _, d, _ in rows)),
        "decisions_by_label": {
            "fraud": dict(Counter(d for y, d, _ in rows if y)),
            "legitimate": dict(Counter(d for y, d, _ in rows if not y)),
        },
        "positive_is_review_or_block": flagged,
        "positive_is_block_only": blocked,
        "latency_ms": {
            "median": round(statistics.median(latencies), 2) if latencies else None,
            "p95": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 2) if latencies else None,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", default="test.jsonl")
    parser.add_argument("--out", default=str(ROOT / "evaluation" / "served_pipeline_report.json"))
    parser.add_argument("--limit", type=int, default=None, help="score only the first N records (smoke test)")
    args = parser.parse_args()

    path = ROOT / "evaluation" / args.split
    raw = path.read_bytes()
    records = [json.loads(line) for line in raw.decode().splitlines() if line.strip()][: args.limit]
    report = {
        "scope": "SYNTHETIC benchmark: served pipeline (backend.api.routes.webhooks.run_pipeline)",
        "warning": "Synthetic data with rule-generated labels. Not a measure of real-world fraud detection.",
        "split": args.split,
        "split_sha256": hashlib.sha256(raw).hexdigest(),
        "records": len(records),
        "exposure_trust_min": exposure_trust_min(),
        "labels": dict(Counter("fraud" if r["label"] else "legitimate" for r in records)),
        "ml_escalation_enabled": os.getenv("NETVRIO_ML_ESCALATE", "false").lower() == "true",
        "runs": [run(records, exposure_feed=False), run(records, exposure_feed=True)],
    }
    Path(args.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import time
from typing import Any, Dict, List

from backend.risk.features import extract_features
from backend.risk.models import RiskAssessment, RiskFactor
from backend.risk.rules import evaluate_amount, evaluate_threat_intel, evaluate_velocity


class DeterministicRiskEngine:
    def analyze(self, event_data: Dict[str, Any], correlation_id: str) -> RiskAssessment:
        features = extract_features(event_data)

        factors: List[RiskFactor] = []
        missing: List[str] = []

        if features['amount'] is None:
            missing.append("amount")
            factors.append(RiskFactor(
                name="insufficient_evidence",
                description="Amount missing or invalid; amount rules could not run",
                score_impact=0.0,
            ))
        else:
            factor_amount = evaluate_amount(features['amount'])
            if factor_amount.score_impact > 0:
                factors.append(factor_amount)
        if not features['customer_id']:
            # Velocity is tracked per customer; without one it is unknown, not "normal".
            missing.append("customer_id")

        factor_velocity = evaluate_velocity(features['velocity_1h'])
        if factor_velocity.score_impact > 0:
            factors.append(factor_velocity)

        factor_ti = evaluate_threat_intel(event_data.get('threat_matches') or [])
        if factor_ti.score_impact > 0:
            factors.append(factor_ti)

        total_score = min(100.0, sum(f.score_impact for f in factors))
        risk_level = "HIGH" if total_score >= 70.0 else "MEDIUM" if total_score >= 30.0 else "LOW"

        return RiskAssessment(
            risk_level=risk_level,
            risk_score=total_score,
            # Rules are deterministic, but a rule that could not run lowers confidence in the score.
            confidence=1.0 if not missing else 0.5,
            risk_factors=factors,
            missing_inputs=missing,
            evidence_ids=[event_data.get('event_id', 'unknown')],
            correlation_id=correlation_id,
            timestamp=int(time.time())
        )

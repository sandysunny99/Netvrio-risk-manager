from backend.risk.models import RiskFactor


def evaluate_amount(amount: float) -> RiskFactor:
    if amount > 100000:
        return RiskFactor(name="critical_amount", description="Transaction amount exceeds 100k", score_impact=95.0)
    if amount > 10000:
        return RiskFactor(name="high_amount", description="Transaction amount exceeds 10k", score_impact=50.0)
    return RiskFactor(name="normal_amount", description="Transaction amount is normal", score_impact=0.0)

def evaluate_velocity(velocity: int) -> RiskFactor:
    if velocity > 5:
        return RiskFactor(name="high_velocity", description="More than 5 transactions in 1h", score_impact=30.0)
    return RiskFactor(name="normal_velocity", description="Velocity is normal", score_impact=0.0)


def evaluate_threat_intel(matches) -> RiskFactor:
    """matches: iterable of (category, confidence[, stale]) from local threat-intel IP lookups.

    Stale matches arrive with their confidence already down-weighted by the indicator store.
    """
    best = max(matches, key=lambda m: m[1], default=None)
    if not best:
        return RiskFactor(name="no_threat_intel", description="No threat-intel match", score_impact=0.0)
    category, confidence = best[0], best[1]
    stale = bool(best[2]) if len(best) > 2 else False
    note = ", stale source" if stale else ""
    return RiskFactor(
        name=f"threat_intel_{category}",
        description=f"Source IP listed as {category.replace('_', ' ')} (confidence {confidence:.2f}{note})",
        score_impact=round(60.0 * float(confidence), 1),
    )

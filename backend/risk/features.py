from typing import Any, Dict


def extract_features(transaction_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extracts features for deterministic risk engine.
    """
    features = {}
    amount = transaction_data.get('amount')
    # bool is an int subclass; a flag is not an amount.
    valid = isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount >= 0
    features['amount'] = float(amount) if valid else None
    features['merchant_id'] = transaction_data.get('merchant_id')
    features['customer_id'] = transaction_data.get('customer_id')
    # Caller hint maxed with velocity observed over accepted traffic (see webhooks.run_pipeline).
    features['velocity_1h'] = transaction_data.get('velocity_1h') or 0
    return features

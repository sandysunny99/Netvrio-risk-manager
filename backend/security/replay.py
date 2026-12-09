import time

from backend.security.idempotency import get_idempotency_store

MAX_AGE_SECONDS = 300

def verify_timestamp(event_timestamp: int, max_age: int = MAX_AGE_SECONDS) -> bool:
    """Reject events older than max_age or more than 60 s in the future."""
    current_time = int(time.time())
    return current_time - event_timestamp <= max_age and event_timestamp - current_time <= 60


def verify_replay(event_id: str, event_timestamp: int, tenant_id: str = "default", max_age: int = MAX_AGE_SECONDS) -> bool:
    """
    Validates timestamp FIRST, then idempotency store.
    """
    # 1-2. Expired or future event -> reject
    if not verify_timestamp(event_timestamp, max_age):
        return False

    # 3. Previously seen -> reject
    # Note: caller is responsible for registering the event *after* signature validation.
    store = get_idempotency_store()
    if store.has_seen(event_id, tenant_id):
        return False

    return True

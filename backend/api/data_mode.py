"""Data-mode labels (NRM-01): where an event came from, decided by the server, never by the payload.

  live_observed  a real payment observed from a configured live source
  provider_test  a gateway's own test/sandbox mode (e.g. Razorpay test keys)
  test_fixture   synthetic traffic: the demo generator, test-mode ingestion, local fixtures

Every decision carries one label in its audit record, API response and live-feed event. Metrics are
reported per label, so synthetic or sandbox traffic can never be counted as observed fraud data.
"""
from enum import Enum
import os

from backend.runtime_env import is_test_env


class DataMode(str, Enum):
    LIVE_OBSERVED = "live_observed"
    PROVIDER_TEST = "provider_test"
    TEST_FIXTURE = "test_fixture"


ALL_MODES = tuple(m.value for m in DataMode)
# Records written before labels existed. Shown separately, never merged into a labelled mode.
UNLABELLED = "unlabelled"

# Gateway adapters: the operator declares whether the configured webhook secret belongs to the
# provider's test or live account. Default is test, so nothing is called "live" by accident.
_PROVIDER_MODE_ENV = {"razorpay": "RAZORPAY_MODE", "youpi": "YOUPI_MODE"}


def resolve_data_mode(source: str) -> DataMode:
    if source == "generator":
        return DataMode.TEST_FIXTURE
    if source in _PROVIDER_MODE_ENV:
        declared = os.getenv(_PROVIDER_MODE_ENV[source], "test").strip().lower()
        return DataMode.LIVE_OBSERVED if declared == "live" else DataMode.PROVIDER_TEST
    # Direct signed ingestion (`POST /webhooks/payment`) and anything else.
    if is_test_env():
        return DataMode.TEST_FIXTURE
    declared = os.getenv("NETVRIO_INGEST_DATA_MODE", DataMode.LIVE_OBSERVED.value).strip().lower()
    return DataMode(declared) if declared in ALL_MODES else DataMode.TEST_FIXTURE

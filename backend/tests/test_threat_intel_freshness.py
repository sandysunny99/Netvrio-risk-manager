"""NRM-15: old threat intel must be flagged stale and must not drive a block on its own."""
import ipaddress

from backend.risk.rules import evaluate_threat_intel
from backend.threat_intel import feeds
from backend.threat_intel.store import (
    STALE_CONFIDENCE_FACTOR,
    IndicatorStore,
    SourceState,
    default_max_age_s,
)

IP = ipaddress.ip_address("185.220.101.7")
NET = ipaddress.ip_network("185.220.101.0/24")


def _store(max_age_s, refreshed_ago):
    store = IndicatorStore()
    store.register_source(SourceState(name="live", category="hijacked_netblock", confidence=0.95, max_age_s=max_age_s))
    store.load_networks("live", [NET])
    store._sources["live"].last_refresh -= refreshed_ago
    return store


def test_fresh_live_source_matches_at_full_confidence():
    [m] = _store(3600, 60).match_ip("t1", IP)
    assert m.stale is False
    assert m.confidence == 0.95
    assert m.to_dict()["stale"] is False


def test_stale_live_source_is_flagged_and_down_weighted():
    [m] = _store(3600, 7200).match_ip("t1", IP)
    assert m.stale is True
    assert m.confidence == round(0.95 * STALE_CONFIDENCE_FACTOR, 3)
    assert m.to_dict()["stale"] is True


def test_source_without_max_age_never_goes_stale():
    [m] = _store(None, 365 * 24 * 3600).match_ip("t1", IP)
    assert m.stale is False and m.confidence == 0.95


def test_status_exposes_age_and_staleness():
    [src] = _store(3600, 7200).sources()
    assert src["stale"] is True
    assert src["max_age_s"] == 3600
    assert src["age_s"] >= 7200


def test_failed_refresh_keeps_old_data_but_it_becomes_stale():
    store = _store(3600, 7200)
    store.mark_error("live", "HTTP 503")
    [src] = store.sources()
    assert src["last_error"] == "HTTP 503" and src["stale"] is True
    assert store.match_ip("t1", IP)[0].stale is True


def test_reload_clears_staleness():
    store = _store(3600, 7200)
    store.load_networks("live", [NET])
    [m] = store.match_ip("t1", IP)
    assert m.stale is False and m.confidence == 0.95


def test_stale_match_alone_cannot_reach_high_risk():
    # Highest built-in feed confidence is 0.95; 60 * 0.95 * 0.5 stays below the 70 HIGH line
    # and below the 30 MEDIUM line on its own.
    factor = evaluate_threat_intel([("hijacked_netblock", round(0.95 * STALE_CONFIDENCE_FACTOR, 3), True)])
    assert factor.score_impact < 30.0
    assert "stale source" in factor.description


def test_two_tuple_matches_still_supported():
    factor = evaluate_threat_intel([("anonymizer", 0.6)])
    assert factor.score_impact == 36.0
    assert "stale" not in factor.description


def test_max_age_env(monkeypatch):
    monkeypatch.delenv("NETVRIO_TI_MAX_AGE_S", raising=False)
    assert default_max_age_s() == 48 * 3600
    monkeypatch.setenv("NETVRIO_TI_MAX_AGE_S", "600")
    assert default_max_age_s() == 600
    for bad in ("0", "-5", "soon"):
        monkeypatch.setenv("NETVRIO_TI_MAX_AGE_S", bad)
        assert default_max_age_s() == 48 * 3600


def test_live_sources_get_max_age_and_seed_does_not(monkeypatch):
    monkeypatch.setenv("NETVRIO_TI_MAX_AGE_S", "900")
    store = IndicatorStore()
    feeds.load_seed(store)
    feeds.register_live_sources(store)
    by_name = {s["name"]: s for s in store.sources()}
    seed = [s for s in by_name.values() if s["max_age_s"] is None]
    live = [s for n, s in by_name.items() if n in {spec.state.name for spec in feeds.FEEDS}]
    assert seed and all(s["stale"] is False for s in seed)
    assert live and all(s["max_age_s"] == 900 for s in live)


def test_intel_status_endpoint_reports_freshness():
    import os

    os.environ.setdefault("WEBHOOK_SECRET", "dummy_webhook_secret")
    from fastapi.testclient import TestClient

    from backend.api.app import app

    res = TestClient(app).get("/intel/status", headers={"x-tenant-id": "t_fresh"})
    assert res.status_code == 200
    for src in res.json()["sources"]:
        assert {"stale", "age_s", "max_age_s"} <= src.keys()

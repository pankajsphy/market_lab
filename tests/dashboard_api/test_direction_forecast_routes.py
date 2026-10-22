from __future__ import annotations

from fastapi.testclient import TestClient

from market_lab.forecasting.direction.store import ForecastStore
from market_lab.dashboard_api import direction_forecast_routes as forecast_routes
from market_lab.dashboard_api.app import app


def _record(symbol="AAA", as_of="2025-01-02T00:00:00", version="v1"):
    return {
        "symbol": symbol, "market": "US", "timeframe": "daily",
        "as_of": as_of, "target_bar_end": None,
        "p_up": 0.64, "p_not_up": 0.36, "model_version": version,
        "coverage": 100, "data_freshness": "historical", "no_call_reason": None,
    }


def test_store_rejects_mismatched_market_clock(tmp_path):
    store = ForecastStore(tmp_path / "forecast.db")
    record = _record(symbol="AU.BHP")
    record["market"] = "US"
    from pytest import raises
    with raises(ValueError, match="market"):
        store.issue(record)


def test_store_can_reconcile_outcomes_only_from_later_bars(tmp_path):
    import pandas as pd
    store = ForecastStore(tmp_path / "forecast.db")
    store.issue(_record())
    frame = pd.DataFrame({"close": [100.0, 102.0]},
                         index=pd.to_datetime(["2025-01-02", "2025-01-03"]))
    assert store.reconcile({"AAA": frame}) == 1
    assert store.latest("AAA")["outcome_up"] == 1
    assert store.latest("AAA")["target_bar_end"] == "2025-01-03T00:00:00"
    assert store.reconcile({"AAA": frame}) == 0


def test_store_issued_forecasts_are_immutable_and_outcomes_are_separate(tmp_path):
    store = ForecastStore(tmp_path / "forecast.db")
    store.issue(_record())
    store.issue(_record())
    assert len(store.history("AAA")) == 1
    assert store.latest("AAA")["p_up"] == 0.64
    changed = _record()
    changed["p_up"] = 0.99
    changed["p_not_up"] = 0.01
    try:
        store.issue(changed)
    except ValueError as exc:
        assert "immutable" in str(exc)
    else:
        raise AssertionError("issued forecast was overwritten")
    store.record_outcome("AAA", "2025-01-02T00:00:00", "v1", outcome_up=1,
                         target_bar_end="2025-01-03T00:00:00")
    assert store.latest("AAA")["outcome_up"] == 1
    assert store.latest("AAA")["p_up"] == 0.64


def test_historical_replay_never_becomes_current_even_on_matching_date():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    class Clock:
        @staticmethod
        def now(tz):
            return datetime(2026, 1, 6, 18, 0, tzinfo=ZoneInfo("Australia/Sydney")).astimezone(tz)
        fromisoformat = staticmethod(datetime.fromisoformat)
    original = forecast_routes.datetime
    forecast_routes.datetime = Clock
    try:
        record = _record(symbol="BHP.AX", as_of="2026-01-06T00:00:00+11:00")
        record["market"] = "AU"
        assert forecast_routes._is_current(record) is False
    finally:
        forecast_routes.datetime = original


def test_api_hides_stale_latest_but_keeps_history(monkeypatch, tmp_path):
    store = ForecastStore(tmp_path / "forecast.db")
    store.issue(_record())
    monkeypatch.setattr(forecast_routes, "store", store)
    client = TestClient(app)
    latest = client.get("/api/forecasting/direction/latest", params={"symbol": "AAA"}).json()
    assert latest["p_up"] is None
    assert "stale" in latest["no_call_reason"]
    assert latest["as_of"] == "2025-01-02T00:00:00"
    history = client.get("/api/forecasting/direction/history", params={"symbol": "AAA"}).json()
    assert history["forecasts"][0]["p_up"] == 0.64


def test_api_returns_no_call_and_history_without_fetching(monkeypatch, tmp_path):
    store = ForecastStore(tmp_path / "forecast.db")
    monkeypatch.setattr(forecast_routes, "store", store)
    client = TestClient(app)
    missing = client.get("/api/forecasting/direction/latest", params={"symbol": "AAA"})
    assert missing.status_code == 200
    assert missing.json()["p_up"] is None
    assert missing.json()["no_call_reason"] == "no issued forecast"
    assert client.get("/api/forecasting/direction/latest", params={"symbol": "AU.BHP"}).json()["market"] == "AU"
    store.issue(_record())
    monkeypatch.setattr(forecast_routes, "_is_current", lambda record: True)
    latest = client.get("/api/forecasting/direction/latest", params={"symbol": "aaa"})
    assert latest.status_code == 200
    assert latest.json()["p_up"] == 0.64
    history = client.get("/api/forecasting/direction/history", params={"symbol": "AAA"}).json()
    assert history["count"] == 1
    assert history["forecasts"][0]["model_version"] == "v1"
    assert client.get("/api/forecasting/direction/latest", params={"symbol": " "}).status_code == 400

"""Adjusted CSV input, and which issued forecast counts for an origin."""
import time

import pandas as pd
import pytest

from market_lab.forecasting.direction.csv_io import load_bar_csv
from market_lab.forecasting.direction.store import ForecastStore


def test_csv_with_adj_close_trains_on_adjusted_prices(tmp_path):
    """A 2:1 split must not become a -50% label. It used to: 'Adj Close' was
    lower-cased to 'adj close' and never read."""
    path = tmp_path / "x.csv"
    pd.DataFrame({
        "Date": ["2025-01-02", "2025-01-03", "2025-01-06"],
        "Open": [200, 200, 100], "High": [202, 202, 101], "Low": [198, 198, 99],
        "Close": [200, 200, 100], "Adj Close": [100, 100, 100], "Volume": [10, 10, 20],
    }).to_csv(path, index=False)
    symbol, frame = load_bar_csv(f"AAA={path}")
    assert list(frame["close"]) == [100, 100, 100]
    assert list(frame["high"]) == [101, 101, 101]                # the whole bar is scaled
    assert "adj close" not in frame


def test_csv_without_adj_close_is_unchanged(tmp_path):
    path = tmp_path / "x.csv"
    pd.DataFrame({"Date": ["2025-01-02"], "Open": [1], "High": [2], "Low": [0.5], "Close": [1.5],
                  "Volume": [10]}).to_csv(path, index=False)
    assert load_bar_csv(f"AAA={path}")[1]["close"].iloc[0] == 1.5


def record(as_of, version, p):
    return {"symbol": "AAPL", "market": "US", "timeframe": "daily", "as_of": as_of, "target_bar_end": None,
            "p_up": p, "p_not_up": 1 - p, "model_version": version, "coverage": 1,
            "data_freshness": "fresh", "no_call_reason": None}


def test_a_retrained_model_never_replaces_the_forecast_made_at_the_time(tmp_path):
    store = ForecastStore(tmp_path / "f.db")
    store.issue(record("2026-01-05", "v1", 0.55))
    time.sleep(0.01)
    store.issue(record("2026-01-05", "v2-retrained", 0.80))          # hindsight, written later
    latest = store.latest("AAPL")
    assert latest["model_version"] == "v1" and latest["p_up"] == pytest.approx(0.55)
    assert [r["model_version"] for r in store.history("AAPL")] == ["v1"]   # one row per origin


def test_history_is_newest_origin_first(tmp_path):
    store = ForecastStore(tmp_path / "f.db")
    store.issue(record("2026-01-05", "v1", 0.55))
    store.issue(record("2026-01-06", "v1", 0.45))
    assert [r["as_of"] for r in store.history("AAPL")] == ["2026-01-06", "2026-01-05"]

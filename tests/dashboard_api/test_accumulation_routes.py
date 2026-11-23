"""The accumulation panel's route: completed sessions only, the sector benchmark
named, and short interest from the right source per market."""

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from market_lab.dashboard_api import accumulation_routes as routes
from market_lab.dashboard_api.app import app
from market_lab.data import benchmarks

client = TestClient(app)


def _frame(n=300, tz="Australia/Sydney", end="2026-11-20"):
    rng = np.random.default_rng(1)
    closes = 2 * np.exp(np.cumsum(rng.normal(0, .02, n)))
    idx = pd.date_range(end=end, periods=n, freq="B", tz=tz)
    return pd.DataFrame({"open": closes, "high": closes * 1.02, "low": closes * .98, "close": closes,
                         "volume": rng.integers(1e6, 5e6, n).astype(float)}, index=idx)


def _patch(monkeypatch, *, shorts=None):
    monkeypatch.setattr(routes, "_bars", lambda symbol: _frame())
    monkeypatch.setattr(routes, "_benchmark_bars", lambda symbol, stock: _frame())
    monkeypatch.setattr(benchmarks, "profile", lambda symbol: {"sector": "Healthcare"})
    monkeypatch.setattr(routes, "_asic_shorts", lambda symbol: shorts or {"available": False, "source": "ASIC", "detail": "x"})


def test_the_report_names_its_session_benchmark_and_readings(monkeypatch):
    _patch(monkeypatch, shorts={"available": True, "source": "ASIC",
                                "points": [{"date": "2026-11-16", "percent": 12.51}]})
    body = client.get("/api/accumulation", params={"symbol": "4dx.ax"}).json()
    assert body["symbol"] == "4DX.AX" and body["market"] == "AU" and body["session"] == "2026-11-20"
    assert body["benchmark"]["symbol"] == "^AXHJ" and body["benchmark"]["available"]
    assert set(body["readings"]) >= {"cmf", "clv", "up_down_volume", "volume_contraction", "relative_return"}
    assert len(body["price"]) == routes.CHART_SESSIONS
    assert body["shorts"]["points"][0]["percent"] == 12.51


def test_a_missing_benchmark_still_reports_the_stock(monkeypatch):
    _patch(monkeypatch)
    monkeypatch.setattr(routes, "_benchmark_bars", lambda symbol, stock: pd.DataFrame())
    body = client.get("/api/accumulation", params={"symbol": "4DX.AX"}).json()
    assert body["benchmark"]["available"] is False and "relative_return" not in body["readings"]


def test_too_little_history_is_a_404_with_the_reason(monkeypatch):
    _patch(monkeypatch)
    monkeypatch.setattr(routes, "_bars", lambda symbol: _frame(n=10))
    response = client.get("/api/accumulation", params={"symbol": "4DX.AX"})
    assert response.status_code == 404 and "completed sessions" in response.json()["detail"]


def test_us_listings_take_short_interest_from_moomoo(monkeypatch):
    _patch(monkeypatch)
    seen = []
    monkeypatch.setattr(routes, "_us_shorts", lambda symbol: seen.append(symbol) or {"available": False, "source": "moomoo", "detail": "x"})
    body = client.get("/api/accumulation", params={"symbol": "AAPL"}).json()
    assert seen == ["AAPL"] and body["shorts"]["source"] == "moomoo" and body["market"] == "US"


def test_asic_history_comes_from_the_cache_only(monkeypatch):
    import market_lab.data.asic_shorts as asic
    monkeypatch.setattr(asic, "short_history", lambda symbol, days: pd.Series(
        [10.5, 12.51], index=pd.to_datetime(["2026-11-13", "2026-11-16"])))
    out = routes._asic_shorts("4DX.AX")
    assert out["available"] and [p["percent"] for p in out["points"]] == [10.5, 12.51]
    monkeypatch.setattr(asic, "short_history", lambda symbol, days: pd.Series(dtype=float))
    assert routes._asic_shorts("4DX.AX")["available"] is False


def test_the_brief_carries_the_same_numbers(monkeypatch):
    _patch(monkeypatch)
    lines = routes.brief_lines("4DX.AX")
    assert lines[0].startswith("ACCUMULATION (completed session 2026-11-20")
    assert any("S&P/ASX 200 Health Care" in line for line in lines)

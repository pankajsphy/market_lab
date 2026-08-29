import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from market_lab.dashboard_api import chart_service
from market_lab.dashboard_api.app import app
from market_lab.dashboard_api.indicators_catalog import INDICATORS


def _fake_ohlcv(n=250):
    rng = np.random.default_rng(1)
    closes = 100.0 + np.cumsum(rng.normal(0.05, 1.0, n))
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {
            "open": closes - rng.normal(0, 0.3, n),
            "high": closes + np.abs(rng.normal(0.5, 0.2, n)),
            "low": closes - np.abs(rng.normal(0.5, 0.2, n)),
            "close": closes,
            "volume": rng.integers(100_000, 900_000, n),
        },
        index=idx,
    )


def test_list_indicators_returns_the_full_catalog():
    client = TestClient(app)
    resp = client.get("/api/indicators")

    assert resp.status_code == 200
    assert resp.json() == INDICATORS


def test_chart_endpoint_returns_a_valid_plotly_figure_spec(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv())
    client = TestClient(app)

    resp = client.get("/api/chart", params={"symbol": "TEST", "indicators": "fair_value_gap,structure"})

    assert resp.status_code == 200
    body = resp.json()
    assert "data" in body
    assert "layout" in body


def test_chart_endpoint_rejects_unknown_indicator(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv())
    client = TestClient(app)

    resp = client.get("/api/chart", params={"symbol": "TEST", "indicators": "not_real"})

    assert resp.status_code == 400


def test_chart_endpoint_404s_on_empty_data(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: pd.DataFrame())
    client = TestClient(app)

    resp = client.get("/api/chart", params={"symbol": "EMPTY"})

    assert resp.status_code == 404


def test_chart_endpoint_504s_on_a_hung_fetch(monkeypatch):
    import time

    monkeypatch.setattr(chart_service, "_OHLCV_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: time.sleep(2) or _fake_ohlcv())
    client = TestClient(app)

    resp = client.get("/api/chart", params={"symbol": "SLOW"})

    assert resp.status_code == 504

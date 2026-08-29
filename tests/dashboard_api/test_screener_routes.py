import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import screener_routes
from market_lab.dashboard_api.app import app
from market_lab.screener.db import ScreenerDB


def _run_frame():
    return pd.DataFrame(
        [
            {"ticker": "MSFT", "market": "NASDAQ", "score": 98.09, "trend_bias": "up",
             "trend_points": 30, "n_active_long_levels": 2, "confluence_points": 10,
             "profile_shape": "P", "value_area_position": "above", "value_area_points": 8,
             "rsi": 61.2, "rsi_points": 5, "price": 495.4, "market_cap": 3.6e12,
             "sector": "Technology", "watchlist": 0},
            # A row with genuine gaps -- a screener run really does produce
            # these, and NaN is not valid JSON.
            {"ticker": "KCN.AX", "market": "ASX", "score": 71.0, "trend_bias": "down",
             "trend_points": 10, "n_active_long_levels": 0, "confluence_points": 0,
             "profile_shape": "b", "value_area_position": "below", "value_area_points": 2,
             "rsi": float("nan"), "rsi_points": 0, "price": 1.23, "market_cap": float("nan"),
             "sector": None, "watchlist": 1},
        ]
    )


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    db = ScreenerDB(db_path=str(tmp_path / "screener.db"))
    db.save_run("2026-08-15", _run_frame(), created_at="2026-08-15T00:00:00+00:00")
    monkeypatch.setattr(screener_routes, "_db", db)
    return db


@pytest.fixture
def client():
    return TestClient(app)


def test_lists_run_dates(client):
    assert client.get("/api/screener/runs").json() == ["2026-08-15"]


def test_returns_a_run(client):
    rows = client.get("/api/screener/runs/2026-08-15").json()
    assert [r["ticker"] for r in rows] == ["MSFT", "KCN.AX"]
    assert rows[0]["score"] == 98.09


def test_missing_values_come_back_as_null_not_nan(client):
    """NaN is a float to pandas but isn't valid JSON -- unconverted it makes
    the whole response unparseable, so a single gappy row would break the
    entire page rather than one cell.
    """
    body = client.get("/api/screener/runs/2026-08-15").text
    assert "NaN" not in body

    gappy = client.get("/api/screener/runs/2026-08-15").json()[1]
    assert gappy["rsi"] is None
    assert gappy["market_cap"] is None


def test_unknown_run_date_404s(client):
    assert client.get("/api/screener/runs/1999-01-01").status_code == 404

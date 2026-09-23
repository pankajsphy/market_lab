"""The Options page's backend.

Two properties carry most of the weight: an uncovered market degrades to a
200 rather than an error, and a contract multiplier the broker disagrees with
is surfaced rather than silently applied.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import options_routes
from market_lab.dashboard_api.app import app

client = TestClient(app)


class _Ctx:
    """Stands in for OpenQuoteContext; tests never open a real one."""

    def __init__(self, **returns):
        self._returns = returns

    def get_market_snapshot(self, codes):
        return 0, self._returns.get("snapshot", pd.DataFrame())

    def get_option_underlying_overview(self, codes):
        return 0, self._returns.get("overview", pd.DataFrame())

    def get_option_expiration_date(self, code):
        return 0, self._returns.get("expirations", pd.DataFrame())


@pytest.fixture
def quote(monkeypatch):
    def _install(**returns):
        ctx = _Ctx(**returns)
        monkeypatch.setattr(options_routes, "_quote", lambda: ctx)
        return ctx

    return _install


# ------------------------------------------------------------- coverage
@pytest.mark.parametrize("path,params", [
    ("/api/options/volatility", {"symbol": "ZIP.AX"}),
    ("/api/options/expirations", {"symbol": "ZIP.AX"}),
    ("/api/options/chain", {"symbol": "ZIP.AX", "expiry": "2026-10-02"}),
])
def test_an_asx_symbol_is_answered_not_refused(path, params):
    """There is no AU options feed on this account. That is an ordinary
    answer with a reason, not a 4xx -- the request was fine."""
    resp = client.get(path, params=params)

    assert resp.status_code == 200
    body = resp.json()
    assert body["covered"] is False
    assert body["detail"]


def test_a_symbol_with_no_listed_options_is_distinct_from_an_uncovered_market(quote):
    """Covered market, no options. Saying "not covered" would blame the feed
    for something true of the symbol."""
    quote(overview=pd.DataFrame([{"code": "US.BTTC", "name": "x", "iv": None,
                                  "call_open_interest": None}]))

    body = client.get("/api/options/volatility", params={"symbol": "BTTC"}).json()

    assert body["covered"] is True
    assert body["listed"] is False


# ------------------------------------------------------------ positions
def _snapshot(multiplier: float):
    return pd.DataFrame([{
        "code": "US.NFLX261002P69000", "name": "NFLX 261002 69 PUT",
        "option_type": "PUT", "option_strike_price": 69.0, "last_price": 0.37,
        "option_implied_volatility": 31.6, "option_delta": -0.18,
        "option_gamma": 0.07, "option_vega": 0.03, "option_theta": -0.0495,
        "option_open_interest": 658, "volume": 10,
        "option_contract_multiplier": multiplier,
        "option_expiry_date_distance": 9,
    }])


def _holding():
    return [{
        "ticker": "NFLX261002P69000", "owner": "Pankaj", "status": "Open",
        "shares": 2.0, "avg_cost": 0.53, "total_cost": 106.0, "market_value": 74.0,
    }]


def test_a_position_reports_exposure_the_premium_never_shows(quote, monkeypatch):
    """Delta x contracts x 100 is how much underlying the position actually
    behaves like. The $106 of premium says nothing about that."""
    quote(snapshot=_snapshot(100.0))
    monkeypatch.setattr("market_lab.dashboard_api.portfolio_service.list_holdings", lambda db: _holding())
    monkeypatch.setattr("market_lab.portfolio.db.PortfolioDB.__init__", lambda self, *a, **k: None)

    row = client.get("/api/options/positions").json()["positions"][0]

    assert row["delta_exposure"] == pytest.approx(-0.18 * 2 * 100)
    assert row["theta_per_day"] == pytest.approx(-0.0495 * 2 * 100)
    assert row["describes"] == "NFLX 02 Oct 2026 69 put"


def test_a_multiplier_the_broker_disagrees_with_is_surfaced(quote, monkeypatch):
    """`contracts.py` documents the 100 as an assumption a symbol cannot
    confirm -- mini and split-adjusted contracts carry their own deliverable.
    The broker reports it, and a mismatch moves every money figure on the
    position, so it must never be applied quietly.
    """
    quote(snapshot=_snapshot(10.0))
    monkeypatch.setattr("market_lab.dashboard_api.portfolio_service.list_holdings", lambda db: _holding())
    monkeypatch.setattr("market_lab.portfolio.db.PortfolioDB.__init__", lambda self, *a, **k: None)

    row = client.get("/api/options/positions").json()["positions"][0]

    assert row["multiplier_reported"] == 10.0
    assert row["multiplier_assumed"] == 100
    assert row["multiplier_disagrees"] is True


def test_an_agreeing_multiplier_is_not_flagged(quote, monkeypatch):
    quote(snapshot=_snapshot(100.0))
    monkeypatch.setattr("market_lab.dashboard_api.portfolio_service.list_holdings", lambda db: _holding())
    monkeypatch.setattr("market_lab.portfolio.db.PortfolioDB.__init__", lambda self, *a, **k: None)

    assert client.get("/api/options/positions").json()["positions"][0]["multiplier_disagrees"] is False


def test_equity_holdings_are_not_treated_as_option_positions(quote, monkeypatch):
    """An OCC symbol is what makes a holding an option. A plain ticker must
    never reach the option snapshot, which would fetch a contract that does
    not exist."""
    quote(snapshot=pd.DataFrame())
    monkeypatch.setattr("market_lab.dashboard_api.portfolio_service.list_holdings", lambda db: [
        {"ticker": "AAPL", "owner": "Pankaj", "status": "Open", "shares": 10.0,
         "avg_cost": 1.0, "total_cost": 10.0, "market_value": 12.0},
    ])
    monkeypatch.setattr("market_lab.portfolio.db.PortfolioDB.__init__", lambda self, *a, **k: None)

    body = client.get("/api/options/positions").json()

    assert body["positions"] == []
    assert "no open option positions" in body["detail"]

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
        "ticker": "NFLX261002P69000", "owner": "Pankaj",
        "shares": 2.0, "avg_cost": 0.53, "total_cost": 106.0,
    }]


def test_a_position_reports_exposure_the_premium_never_shows(quote, monkeypatch):
    """Delta x contracts x 100 is how much underlying the position actually
    behaves like. The $106 of premium says nothing about that."""
    quote(snapshot=_snapshot(100.0))
    monkeypatch.setattr(options_routes, "_option_holdings", _holding)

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
    monkeypatch.setattr(options_routes, "_option_holdings", _holding)

    row = client.get("/api/options/positions").json()["positions"][0]

    assert row["multiplier_reported"] == 10.0
    assert row["multiplier_assumed"] == 100
    assert row["multiplier_disagrees"] is True


def test_an_agreeing_multiplier_is_not_flagged(quote, monkeypatch):
    quote(snapshot=_snapshot(100.0))
    monkeypatch.setattr(options_routes, "_option_holdings", _holding)

    assert client.get("/api/options/positions").json()["positions"][0]["multiplier_disagrees"] is False


def test_equity_holdings_are_not_treated_as_option_positions(quote, monkeypatch):
    """An OCC symbol is what makes a holding an option. A plain ticker must
    never reach the option snapshot, which would fetch a contract that does
    not exist."""
    quote(snapshot=pd.DataFrame())
    # `_option_holdings` filters to OCC symbols, so an equity book is empty.
    monkeypatch.setattr(options_routes, "_option_holdings", lambda: [])

    body = client.get("/api/options/positions").json()

    assert body["positions"] == []
    assert "no open option positions" in body["detail"]


def test_positions_never_fetches_equity_prices(monkeypatch, quote):
    """The bug this came from: rendering three option rows went through
    `list_holdings`, which enriches *every* open ticker with a live daily
    close -- fourteen equity fetches that tripped the gateway's 60-per-30s
    candlestick limit and returned a 500 on a page with nothing to do with
    equity prices.
    """
    quote(snapshot=_snapshot(100.0))

    def _never(*a, **k):
        raise AssertionError("the options page must not fetch equity quotes")

    monkeypatch.setattr("market_lab.dashboard_api.portfolio_service.list_holdings", _never)
    monkeypatch.setattr(options_routes, "_option_holdings", _holding)

    assert client.get("/api/options/positions").status_code == 200


def test_market_value_comes_from_the_contracts_own_live_price(quote, monkeypatch):
    """An option moves all session; a daily close is the wrong instrument to
    value it with, and the snapshot is already in hand."""
    quote(snapshot=_snapshot(100.0))
    monkeypatch.setattr(options_routes, "_option_holdings", _holding)

    row = client.get("/api/options/positions").json()["positions"][0]

    # last_price 0.37 x 2 contracts x 100.
    assert row["market_value"] == pytest.approx(74.0)


def test_a_ledger_failure_is_reported_rather_than_escaping_as_a_500(quote, monkeypatch):
    """A 500 tells the user nothing and looks like a crash. This is an
    upstream read that failed, which is a 502 with a reason."""
    quote(snapshot=_snapshot(100.0))

    def boom():
        raise RuntimeError("database locked")

    monkeypatch.setattr(options_routes, "_option_holdings", boom)

    resp = client.get("/api/options/positions")

    assert resp.status_code == 502
    assert "ledger" in resp.json()["detail"]


# ------------------------------------------------- unrecognised symbols
class _UnknownCtx:
    """A gateway that does not recognise the code."""

    def _unknown(self, *a, **k):
        return -1, "Unknown stock. NFL"

    get_market_snapshot = _unknown
    get_option_underlying_overview = _unknown
    get_option_expiration_date = _unknown


@pytest.mark.parametrize("path,params,empty_key", [
    ("/api/options/volatility", {"symbol": "NFL"}, None),
    ("/api/options/expirations", {"symbol": "NFL"}, "expirations"),
])
def test_a_symbol_the_broker_does_not_know_is_answered_not_errored(
    path, params, empty_key, monkeypatch
):
    """Every partially typed ticker produces this. Treating it as an outage
    means an error banner flickering through "N", "NF", "NFL" on the way to
    "NFLX" -- and it is not an outage, it is a fair question with a negative
    answer.
    """
    monkeypatch.setattr(options_routes, "_quote", lambda: _UnknownCtx())

    resp = client.get(path, params=params)

    assert resp.status_code == 200
    body = resp.json()
    assert body["listed"] is False
    assert "does not recognise" in body["detail"]
    if empty_key:
        assert body[empty_key] == []


def test_a_real_gateway_failure_is_still_an_error(monkeypatch):
    """The distinction that makes the above safe: an unreachable gateway
    must not be reported as "no such symbol", which would read as a settled
    negative answer about a name that may well exist.
    """
    class _Broken:
        def get_option_underlying_overview(self, codes):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(options_routes, "_quote", lambda: _Broken())

    assert client.get("/api/options/volatility", params={"symbol": "NFLX"}).status_code == 502


def test_unknown_symbol_detection_does_not_swallow_other_failures():
    assert options_routes._is_unknown_symbol(Exception("Unknown stock. NFL"))
    assert not options_routes._is_unknown_symbol(Exception("connection refused"))
    assert not options_routes._is_unknown_symbol(Exception("high frequency"))

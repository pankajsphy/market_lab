"""Routes over the ASIC short-position feed.

The distinctions these pin are the ones that turn into wrong statements on
screen if they collapse: not-covered vs not-reported vs zero, and reading
being cache-only while only the POST downloads.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import shorts_routes
from market_lab.dashboard_api.app import app
from market_lab.data.asic_shorts import ShortPosition, ShortTrend

client = TestClient(app)


def _trend(**kw):
    position = ShortPosition(
        code="ZIP", name="ZIP CO LTD.. ORDINARY", report_date=date(2026, 9, 2),
        short_shares=155_912_833.0, shares_on_issue=1_245_921_802.0,
        percent=12.51385382, report_lag_days=4, rank=4, reported_products=771,
    )
    base = dict(change_1w=1.73, change_1m=4.93, change_3m=1.77,
                percentile=98.9, observations=276)
    return ShortTrend(position=position, **{**base, **kw})


def test_an_asx_symbol_returns_level_rank_and_staleness(monkeypatch):
    monkeypatch.setattr(shorts_routes, "short_trend", lambda *a, **k: _trend())

    body = client.get("/api/shorts", params={"symbol": "ZIP.AX"}).json()

    assert body["covered"] and body["reported"]
    assert body["percent"] == pytest.approx(12.51385382)
    assert (body["rank"], body["reported_products"]) == (4, 771)
    assert body["report_date"] == "2026-09-02"
    assert body["report_lag_days"] == 4


def test_a_us_symbol_never_reaches_the_asic_feed(monkeypatch):
    """"The feed doesn't cover this market" and "nobody is short" are
    different claims, and the UI branches on which one it got.

    US names now route to moomoo instead of returning `covered: false`, but
    the thing this test was written to protect still holds: an American
    ticker must never be looked up in ASIC's register, whose codes are ASX
    products and whose rank is meaningless outside that market.
    """
    def _never(*a, **k):
        raise AssertionError("a US symbol must not reach the ASIC feed")

    monkeypatch.setattr(shorts_routes, "short_trend", _never)
    monkeypatch.setattr(
        shorts_routes, "_us_short_interest",
        lambda symbol: {"symbol": symbol, "covered": True, "reported": False, "source": "moomoo"},
    )

    body = client.get("/api/shorts", params={"symbol": "AAPL"}).json()

    assert body["source"] == "moomoo"


def test_an_unreported_asx_product_is_covered_but_not_reported(monkeypatch):
    """Only products with a position appear in the file, so absence means the
    position was not reported -- never that the percent is zero.
    """
    monkeypatch.setattr(shorts_routes, "short_trend", lambda *a, **k: None)

    body = client.get("/api/shorts", params={"symbol": "KCN.AX"}).json()

    assert body["covered"] is True
    assert body["reported"] is False
    assert "percent" not in body


def test_a_blank_symbol_is_rejected():
    assert client.get("/api/shorts", params={"symbol": "  "}).status_code == 400


def test_a_feed_failure_is_a_502_not_a_silent_zero(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("asic down")

    monkeypatch.setattr(shorts_routes, "short_trend", _boom)

    assert client.get("/api/shorts", params={"symbol": "ZIP.AX"}).status_code == 502


def test_refresh_reports_what_the_cache_now_holds(monkeypatch):
    monkeypatch.setattr(
        shorts_routes, "refresh_cache",
        lambda **k: {"downloaded": 2, "already_cached": 19, "unavailable": 1,
                     "report_dates": 302, "earliest": "2025-07-01", "latest": "2026-09-04"},
    )

    body = client.post("/api/shorts/refresh").json()

    assert body["downloaded"] == 2
    assert body["latest"] == "2026-09-04"


def test_refresh_is_bounded(monkeypatch):
    """A full backfill is ~300 requests and belongs in the script, not behind
    a button someone can hold down.
    """
    monkeypatch.setattr(shorts_routes, "refresh_cache", lambda **k: {})

    assert client.post("/api/shorts/refresh", params={"days": 5000}).status_code == 422
    assert client.post("/api/shorts/refresh", params={"days": 0}).status_code == 422


def test_reading_never_downloads(monkeypatch):
    """The GET must stay cache-only: a page load that fetched a year of
    reports would cost minutes the first time anyone opened the page.
    """
    def _never(**k):
        raise AssertionError("the read path must not refresh the cache")

    monkeypatch.setattr(shorts_routes, "refresh_cache", _never)
    monkeypatch.setattr(shorts_routes, "short_trend", lambda *a, **k: _trend())

    assert client.get("/api/shorts", params={"symbol": "ZIP.AX"}).status_code == 200

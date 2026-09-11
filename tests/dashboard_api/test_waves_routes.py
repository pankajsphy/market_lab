"""Routes over the wave entry zones.

What these pin is what the panel must never blur: an invalidated zone is not
served, a reached zone is not a confirmed one, and the ordering puts what
price is near ahead of what already fired.
"""

from datetime import datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.core.wave_entries import WaveEntry
from market_lab.dashboard_api import waves_routes
from market_lab.dashboard_api.app import app

client = TestClient(app)
T0 = datetime(2026, 1, 1)


def _frame(last: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=120, freq="D")
    return pd.DataFrame(
        {"open": last, "high": last + 1, "low": last - 1, "close": last, "volume": 1e6},
        index=idx,
    )


def _entry(*, zone_low, zone_high, status="reached", kind="wave_two", direction="long",
           invalidation=90.0, knowable=T0):
    return WaveEntry(
        kind=kind, direction=direction, zone_low=zone_low, zone_high=zone_high,
        deep_edge=zone_low - 1, invalidation=invalidation, target=zone_high + 20,
        target_basis="wave 3 at 1.618 x wave 1",
        origin=90.0, extreme=110.0, origin_date=T0, extreme_date=T0,
        knowable_at=knowable, status=status,
        detail={"rule": "rule 1: wave 2 cannot retrace all of wave 1"},
    )


def _patch(monkeypatch, entries):
    monkeypatch.setattr(waves_routes, "_fetch_ohlcv_with_timeout", lambda *a, **k: _frame(),
                        raising=False)
    import market_lab.dashboard_api.chart_service as cs
    monkeypatch.setattr(cs, "_fetch_ohlcv_with_timeout", lambda *a, **k: _frame())
    import market_lab.core.wave_entries as we
    monkeypatch.setattr(we, "find_wave_entries", lambda *a, **k: entries)


def test_an_entry_carries_its_invalidation_and_its_rule(monkeypatch):
    """"A wave count is not a signal -- it is a map of where you are." The map
    is only worth anything because of the level that kills it.
    """
    _patch(monkeypatch, [_entry(zone_low=98.0, zone_high=102.0)])

    body = client.get("/api/wave-entries", params={"symbol": "AAPL"}).json()

    assert body["entries"][0]["invalidation"] == pytest.approx(90.0)
    assert "rule 1" in body["entries"][0]["rule"]


def test_invalidated_zones_are_not_served(monkeypatch):
    """The count discarded them. Listing them is the constant relabeling the
    lesson refuses to support.
    """
    _patch(monkeypatch, [
        _entry(zone_low=98.0, zone_high=102.0, status="invalidated"),
        _entry(zone_low=95.0, zone_high=96.0, status="pending"),
    ])

    body = client.get("/api/wave-entries", params={"symbol": "AAPL"}).json()

    assert [e["status"] for e in body["entries"]] == ["pending"]


def test_invalidated_zones_can_be_asked_for_explicitly(monkeypatch):
    _patch(monkeypatch, [_entry(zone_low=98.0, zone_high=102.0, status="invalidated")])

    body = client.get(
        "/api/wave-entries", params={"symbol": "AAPL", "include_invalidated": True}
    ).json()

    assert len(body["entries"]) == 1


def test_nearest_price_comes_first_not_confirmed(monkeypatch):
    """A confirmed entry already fired -- price has left the zone by
    definition. Ranking by status buries the pending zone next to price under
    historical ones far away.
    """
    _patch(monkeypatch, [
        _entry(zone_low=60.0, zone_high=62.0, status="confirmed"),
        _entry(zone_low=99.0, zone_high=101.0, status="pending"),
    ])

    body = client.get("/api/wave-entries", params={"symbol": "AAPL"}).json()

    assert body["entries"][0]["status"] == "pending"
    assert body["entries"][0]["distance_pct"] == pytest.approx(0.0)


def test_the_status_of_every_entry_is_preserved(monkeypatch):
    """Reached and confirmed are 49.6% and 63.0%. Collapsing them would make
    the panel advertise the coin flip.
    """
    _patch(monkeypatch, [
        _entry(zone_low=99.0, zone_high=101.0, status="reached"),
        _entry(zone_low=97.0, zone_high=98.0, status="confirmed"),
    ])

    body = client.get("/api/wave-entries", params={"symbol": "AAPL"}).json()

    assert {e["status"] for e in body["entries"]} == {"reached", "confirmed"}


def test_the_total_is_reported_alongside_the_slice(monkeypatch):
    _patch(monkeypatch, [
        _entry(zone_low=90.0 + i, zone_high=91.0 + i, status="pending") for i in range(12)
    ])

    body = client.get("/api/wave-entries", params={"symbol": "AAPL", "limit": 3}).json()

    assert len(body["entries"]) == 3
    assert body["total"] == 12


def test_a_blank_symbol_is_rejected():
    assert client.get("/api/wave-entries", params={"symbol": " "}).status_code == 400


def test_no_bars_is_an_empty_answer_not_an_error(monkeypatch):
    import market_lab.dashboard_api.chart_service as cs
    monkeypatch.setattr(cs, "_fetch_ohlcv_with_timeout", lambda *a, **k: None)

    body = client.get("/api/wave-entries", params={"symbol": "NOPE"}).json()

    assert body["entries"] == []

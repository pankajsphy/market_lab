"""The broker history routes, with OpenD replaced by a fake.

These never touch a socket. What they pin is the behaviour chosen around
two awkward broker facts -- that a first fill later than the requested start
has no single explanation, and that cash flow can only be read one clearing
date at a time -- since both are the kind of thing a later refactor would
"simplify" back into a bug.
"""

import datetime as dt

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import moomoo_routes
from market_lab.dashboard_api.app import app

RET_OK = 0


class FakeTradeCtx:
    """Stands in for `OpenSecTradeContext`.

    `cash_by_date` maps an ISO date to the rows that date should return;
    `fail_on` makes one date error, which is how the abort-on-failure
    behaviour gets tested.
    """

    def __init__(self, *, deals=None, cash_by_date=None, fail_on=None):
        self._deals = deals if deals is not None else []
        self._cash = cash_by_date or {}
        self._fail_on = fail_on
        self.deal_calls: list[dict] = []
        self.cash_dates: list[str] = []

    def history_deal_list_query(self, **kwargs):
        self.deal_calls.append(kwargs)
        return RET_OK, pd.DataFrame(self._deals)

    def get_acc_cash_flow(self, *, clearing_date, trd_env, acc_id):
        self.cash_dates.append(clearing_date)
        if clearing_date == self._fail_on:
            return 1, "simulated OpenD failure"
        return RET_OK, pd.DataFrame(self._cash.get(clearing_date, []))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(moomoo_routes, "_real_acc_id", lambda owner=None: 4242)
    moomoo_routes._cashflow_cache.clear()
    return TestClient(app)


def _install(monkeypatch, ctx):
    monkeypatch.setattr(moomoo_routes, "_trade", lambda owner=None: ctx)
    return ctx


def _flow(date, direction="IN", kind="Bank Transfer Deposits"):
    return {
        "cashflow_id": f"{date}-1", "clearing_date": date, "settlement_date": date,
        "currency": "AUD", "cashflow_type": kind, "cashflow_direction": direction,
        "cashflow_amount": 100.0, "cashflow_remark": "", "create_time": f"{date} 10:00:00",
    }


# ------------------------------------------------------------------ deals
def test_deals_defaults_to_the_last_90_days(client, monkeypatch):
    ctx = _install(monkeypatch, FakeTradeCtx())

    client.get("/api/moomoo/deals")

    call = ctx.deal_calls[0]
    span = dt.date.fromisoformat(call["end"]) - dt.date.fromisoformat(call["start"])
    assert span.days == 89  # inclusive of both ends


def test_deals_reports_the_gap_without_explaining_it(client, monkeypatch):
    """A first fill later than the requested start has two possible causes --
    nothing was traded that early, or the broker stopped serving it -- and
    one query cannot separate them. The route reports the size of the gap and
    names the ambiguity rather than picking a side.
    """
    _install(monkeypatch, FakeTradeCtx(deals=[
        {"code": "AU.ZIP", "qty": 10, "price": 2.5, "create_time": "2026-04-27 10:00:00"},
    ]))

    body = client.get("/api/moomoo/deals", params={"start": "2024-01-01", "end": "2026-09-06"}).json()

    assert body["count"] == 1
    assert body["requested"]["start"] == "2024-01-01"
    assert body["returned"]["start"] == "2026-04-27"
    assert body["short_by_days"] == 847
    assert "cannot tell which" in body["note"]


def test_deals_says_nothing_when_the_window_was_honoured(client, monkeypatch):
    _install(monkeypatch, FakeTradeCtx(deals=[
        {"code": "AU.ZIP", "qty": 10, "price": 2.5, "create_time": "2026-08-01 10:00:00"},
    ]))

    body = client.get("/api/moomoo/deals", params={"start": "2026-08-01", "end": "2026-09-06"}).json()

    assert body["short_by_days"] is None
    assert body["note"] is None


def test_deals_with_no_rows_claims_no_shortfall(client, monkeypatch):
    """An empty window is not evidence of truncation."""
    _install(monkeypatch, FakeTradeCtx(deals=[]))

    body = client.get("/api/moomoo/deals", params={"start": "2026-08-01", "end": "2026-09-06"}).json()

    assert body["count"] == 0
    assert body["short_by_days"] is None


def test_deals_passes_the_code_filter_through(client, monkeypatch):
    ctx = _install(monkeypatch, FakeTradeCtx())

    client.get("/api/moomoo/deals", params={"code": "US.AAPL"})

    assert ctx.deal_calls[0]["code"] == "US.AAPL"


# --------------------------------------------------------------- cashflow
def test_cashflow_walks_the_range_one_clearing_date_at_a_time(client, monkeypatch):
    """The broker refuses a ranged query, so the loop is the whole point."""
    ctx = _install(monkeypatch, FakeTradeCtx(cash_by_date={"2026-09-01": [_flow("2026-09-01")]}))

    body = client.get(
        "/api/moomoo/cashflow", params={"start": "2026-09-01", "end": "2026-09-03"}
    ).json()

    assert ctx.cash_dates == ["2026-09-01", "2026-09-02", "2026-09-03"]
    assert body["count"] == 1
    assert body["types"] == {"Bank Transfer Deposits": 1}


def test_cashflow_skips_weekends_by_default(client, monkeypatch):
    # 2026-09-05 and 06 are a Saturday and Sunday.
    ctx = _install(monkeypatch, FakeTradeCtx())

    client.get("/api/moomoo/cashflow", params={"start": "2026-09-04", "end": "2026-09-07"})

    assert ctx.cash_dates == ["2026-09-04", "2026-09-07"]


def test_weekends_can_be_included(client, monkeypatch):
    ctx = _install(monkeypatch, FakeTradeCtx())

    client.get(
        "/api/moomoo/cashflow",
        params={"start": "2026-09-04", "end": "2026-09-07", "skip_weekends": "false"},
    )

    assert len(ctx.cash_dates) == 4


def test_settled_days_are_cached_but_today_is_not(client, monkeypatch):
    """A past clearing date has settled and cannot change; today is still
    moving, so re-reading it must hit the broker.
    """
    today = dt.date.today()
    earlier = today - dt.timedelta(days=1)
    ctx = _install(monkeypatch, FakeTradeCtx())

    params = {"start": earlier.isoformat(), "end": today.isoformat(), "skip_weekends": "false"}
    client.get("/api/moomoo/cashflow", params=params)
    first_pass = list(ctx.cash_dates)
    body = client.get("/api/moomoo/cashflow", params=params).json()

    assert first_pass == [earlier.isoformat(), today.isoformat()]
    # Second pass re-reads only today.
    assert ctx.cash_dates[len(first_pass):] == [today.isoformat()]
    assert body["days_from_cache"] == 1
    assert body["days_fetched"] == 1


def test_a_failing_day_aborts_rather_than_leaving_a_hole(client, monkeypatch):
    """A silently skipped day in a cash-flow reconciliation is
    indistinguishable from "no money moved", which is worse than an error.
    """
    _install(monkeypatch, FakeTradeCtx(
        cash_by_date={"2026-09-01": [_flow("2026-09-01")]}, fail_on="2026-09-02",
    ))

    response = client.get(
        "/api/moomoo/cashflow", params={"start": "2026-09-01", "end": "2026-09-03"}
    )

    assert response.status_code == 502
    assert "2026-09-02" in response.json()["detail"]


def test_cashflow_filters_by_direction(client, monkeypatch):
    _install(monkeypatch, FakeTradeCtx(cash_by_date={
        "2026-09-01": [_flow("2026-09-01", "IN"), _flow("2026-09-01", "OUT", "Others")],
    }))

    body = client.get(
        "/api/moomoo/cashflow",
        params={"start": "2026-09-01", "end": "2026-09-01", "direction": "out"},
    ).json()

    assert body["count"] == 1
    assert body["flows"][0]["cashflow_direction"] == "OUT"


def test_an_oversized_range_is_refused_with_the_reason(client, monkeypatch):
    """Every day is its own round trip, so a multi-year range is a batch job,
    not an HTTP request.
    """
    _install(monkeypatch, FakeTradeCtx())

    response = client.get(
        "/api/moomoo/cashflow", params={"start": "2020-01-01", "end": "2026-09-06"}
    )

    assert response.status_code == 400
    assert "one clearing date per call" in response.json()["detail"]


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-09-06", "end": "2026-08-01"},
        {"start": "not-a-date"},
        {"start": "2026-09-01", "end": "2026-09-02", "direction": "sideways"},
    ],
)
def test_bad_input_is_rejected(client, monkeypatch, params):
    _install(monkeypatch, FakeTradeCtx())

    assert client.get("/api/moomoo/cashflow", params=params).status_code == 400

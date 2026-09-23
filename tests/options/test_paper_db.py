"""Hypothetical positions, marked from the archive.

The properties worth pinning are the ones that keep paper separate from real
money, and the ones that stop a position quietly rotting once its contracts
expire.
"""

import datetime as dt

import pandas as pd
import pytest

from market_lab.options.marks_db import OptionMarksDB
from market_lab.options.paper_db import PaperDB, mark_history, settlement


@pytest.fixture
def paper(tmp_path):
    return PaperDB(db_path=str(tmp_path / "paper.db"))


@pytest.fixture
def marks(tmp_path):
    return OptionMarksDB(db_path=str(tmp_path / "marks.db"))


def _leg(code="US.NFLX261002P69000", quantity=1, price=0.37, **over):
    leg = {"kind": "option", "code": code, "quantity": quantity,
           "multiplier": 100, "price": price, "price_basis": "mid", "iv": 0.318}
    leg.update(over)
    return leg


def _mark(code="US.NFLX261002P69000", **over):
    row = {"code": code, "symbol": "NFLX", "expiry": "2026-10-02", "right": "P",
           "strike": 69.0, "bid": 0.36, "ask": 0.38, "last_price": 0.37,
           "underlying_spot": 72.16}
    row.update(over)
    return row


# ------------------------------------------------------------- the basics
def test_a_position_round_trips_with_its_legs(paper):
    position_id = paper.open_position(
        name="NFLX put", symbol="NFLX", legs=[_leg()], net_cost=74.0,
        spot=72.16, rate=0.04, rate_source="fitted",
    )

    found = paper.position(position_id)
    assert found["symbol"] == "NFLX"
    assert found["status"] == "open"
    assert len(found["legs"]) == 1
    assert found["legs"][0]["quantity"] == 1


def test_the_assumptions_at_open_are_frozen_with_it(paper):
    """What makes the record evidence rather than an anecdote: any past mark
    can be reproduced because the inputs were written down."""
    position_id = paper.open_position(
        name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0,
        spot=72.16, rate=0.04, rate_source="fitted to the broker's Greeks",
    )

    found = paper.position(position_id)
    assert found["spot_at_open"] == pytest.approx(72.16)
    assert found["rate_at_open"] == pytest.approx(0.04)
    assert "fitted" in found["rate_source"]


def test_a_position_carries_the_currency_of_its_underlying(paper):
    """Paper P&L is never summed into the real portfolio's totals, and never
    across currencies -- the same rule the real ledger already follows."""
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0)

    assert paper.position(position_id)["currency"] == "USD"


def test_a_position_needs_at_least_one_leg(paper):
    with pytest.raises(ValueError, match="at least one leg"):
        paper.open_position(name="x", symbol="NFLX", legs=[], net_cost=0.0)


def test_closing_is_idempotent_and_reported(paper):
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0)

    assert paper.close_position(position_id) is True
    assert paper.close_position(position_id) is False   # already closed
    assert paper.position(position_id)["status"] == "closed"


def test_a_hypothesis_may_be_deleted_unlike_a_real_trade(paper):
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0)

    assert paper.delete_position(position_id) is True
    assert paper.position(position_id) is None


def test_deleting_a_position_leaves_the_archive_alone(paper, marks):
    """Those marks belong to the market, not to this position -- and another
    position may hold the same contract."""
    marks.record([_mark()], as_of=dt.date(2026, 9, 23))
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0)

    paper.delete_position(position_id)

    assert len(marks.marks_for("US.NFLX261002P69000")) == 1


# ------------------------------------------------------- history from marks
def test_history_is_a_view_over_the_archive(paper, marks):
    """Not stored, so a position opened today already has a series going back
    to whenever archiving started."""
    for i, day in enumerate([dt.date(2026, 9, 21), dt.date(2026, 9, 22), dt.date(2026, 9, 23)]):
        marks.record([_mark(bid=0.30 + i * 0.05, ask=0.32 + i * 0.05)], as_of=day)

    position_id = paper.open_position(
        name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0,
        opened_at="2026-09-23",
    )
    history = mark_history(paper.position(position_id), marks)

    assert [m.as_of for m in history] == ["2026-09-21", "2026-09-22", "2026-09-23"]
    # 1 contract x 100 x mid 0.41 on the last day, less the 74 paid.
    assert history[-1].value == pytest.approx(41.0)
    assert history[-1].pnl == pytest.approx(-33.0)


def test_a_day_missing_one_leg_is_flagged_rather_than_half_valued(paper, marks):
    """A two-leg spread priced from one leg is not a cheap approximation --
    it is a different position, and reporting it as the real value would be
    wrong by the whole missing leg."""
    day = dt.date(2026, 9, 23)
    marks.record([_mark(code="US.NFLX261002P69000")], as_of=day)
    # The second leg was never archived.

    position_id = paper.open_position(
        name="spread", symbol="NFLX", net_cost=40.0,
        legs=[_leg(code="US.NFLX261002P69000"),
              _leg(code="US.NFLX261002P67000", quantity=-1, price=0.15)],
    )
    history = mark_history(paper.position(position_id), marks)

    assert len(history) == 1
    assert history[0].complete is False


def test_a_mid_is_preferred_to_a_last_price(paper, marks):
    """A last price can be hours old; a quote is a current statement."""
    marks.record([_mark(bid=0.50, ask=0.60, last_price=0.20)], as_of=dt.date(2026, 9, 23))
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=0.0)

    assert mark_history(paper.position(position_id), marks)[0].value == pytest.approx(55.0)


def test_an_unquoted_day_falls_back_to_the_last_price(paper, marks):
    marks.record([_mark(bid=None, ask=None, last_price=0.44)], as_of=dt.date(2026, 9, 23))
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=0.0)

    assert mark_history(paper.position(position_id), marks)[0].value == pytest.approx(44.0)


# ------------------------------------------------------------- settlement
def test_an_expiring_position_settles_to_intrinsic(paper):
    """Without this a paper position freezes at its last mark forever: the
    contract stops being quoted and nothing says why."""
    position_id = paper.open_position(
        name="long put", symbol="NFLX", legs=[_leg()], net_cost=74.0,
    )

    result = settlement(paper.position(position_id),
                        on=dt.date(2026, 10, 2), underlying_close=65.0)

    assert result["settlement_value"] == pytest.approx(400.0)   # (69-65) x 100
    assert result["pnl"] == pytest.approx(326.0)
    assert result["assignments"] == []


def test_a_short_leg_finishing_in_the_money_is_described_not_simulated(paper):
    """A flag saying what would have happened is honest; an invented stock
    leg carried forward is not."""
    position_id = paper.open_position(
        name="short put", symbol="NFLX", net_cost=-74.0,
        legs=[_leg(quantity=-1)],
    )

    result = settlement(paper.position(position_id),
                        on=dt.date(2026, 10, 2), underlying_close=65.0)

    assert len(result["assignments"]) == 1
    assert "100 shares would have been bought at 69" in result["assignments"][0]


def test_a_position_that_has_not_expired_does_not_settle(paper):
    position_id = paper.open_position(name="x", symbol="NFLX", legs=[_leg()], net_cost=74.0)

    assert settlement(paper.position(position_id),
                      on=dt.date(2026, 9, 23), underlying_close=72.0) is None


def test_an_out_of_the_money_short_leg_is_not_flagged_as_assigned(paper):
    position_id = paper.open_position(
        name="short put", symbol="NFLX", legs=[_leg(quantity=-1)], net_cost=-74.0,
    )

    result = settlement(paper.position(position_id),
                        on=dt.date(2026, 10, 2), underlying_close=80.0)

    assert result["assignments"] == []
    assert result["pnl"] == pytest.approx(74.0)   # kept the credit

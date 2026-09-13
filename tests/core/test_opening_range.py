"""Opening range breakouts (Market Concepts lesson 17).

Sessions are built by hand as 15-minute bars so each test states exactly which
shape it asserts about.

Three tests carry the module, and each pins one of the lesson's four named
mistakes: the range must form fully before anything counts as a break, the
stop is the far side of the range and never inside it, and a wick through the
edge is not a break.
"""

import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.opening_range import find_opening_range_breaks, find_opening_ranges


def _session(day: str, bars: list[tuple]) -> pd.DataFrame:
    """`bars` is a list of (open, high, low, close), 15 minutes apart."""
    idx = pd.date_range(f"{day} 09:45", periods=len(bars), freq="15min")
    o, h, low, c = zip(*bars)
    return pd.DataFrame(
        {"open": o, "high": h, "low": low, "close": c, "volume": 1_000_000.0}, index=idx
    )


def _flat(n: int, price: float = 100.0) -> list[tuple]:
    return [(price, price + 0.5, price - 0.5, price)] * n


def _breaks_up(day="2026-01-05"):
    """Range 99.5-100.5 over two bars, then a decisive close above it.

    Padded past ATR's warm-up so `momentum_atr` is gradeable -- the short
    version is exercised separately by the ungradeable test below.
    """
    return _session(day, _flat(2) + [(100, 103, 100, 102.5)] + _flat(22, 102.5))


# ------------------------------------------------------------------ the range
def test_the_range_is_the_first_thirty_minutes():
    df = _breaks_up()

    ranges = find_opening_ranges(df)

    assert len(ranges) == 1
    assert ranges[0].bars == 2  # 30 minutes of 15-minute bars
    assert (ranges[0].low, ranges[0].high) == pytest.approx((99.5, 100.5))


def test_the_bar_count_follows_the_frames_own_spacing():
    """The same 30 minutes is two bars on a 15-min frame and six on a 5-min
    one. Hardcoding either would silently measure a different range.
    """
    idx = pd.date_range("2026-01-05 09:35", periods=20, freq="5min")
    df = pd.DataFrame(
        {"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0, "volume": 1e6}, index=idx
    )

    ranges = find_opening_ranges(df)

    assert ranges[0].bars == 6


def test_a_daily_frame_has_no_opening_range():
    """A "first 30 minutes" on daily bars is the whole session, and returning
    the day's own range would quietly look like an opening range.
    """
    idx = pd.date_range("2026-01-01", periods=60, freq="D")
    daily = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e6}, index=idx
    )

    assert find_opening_ranges(daily) == []


def test_a_session_too_short_to_trade_is_skipped():
    """Two bars of range and one bar left is not a session anyone traded."""
    assert find_opening_ranges(_session("2026-01-05", _flat(3))) == []


# ----------------------------------------------------------------- the break
def test_a_decisive_close_beyond_the_edge_is_a_break():
    df = _breaks_up()
    breaks = find_opening_range_breaks(df, atr=compute_atr(df, window=3))

    assert len(breaks) == 1
    assert breaks[0].direction == "long"
    assert breaks[0].level == pytest.approx(100.5)
    assert breaks[0].decisive


def test_a_wick_through_the_edge_is_not_a_break():
    """The lesson's whole complaint about fake-outs is moves that do not hold,
    and a wick through the edge is that by definition.
    """
    df = _session("2026-01-05", _flat(2) + [(100, 104, 100, 100.2)] + _flat(5))

    assert find_opening_range_breaks(df) == []


def test_nothing_inside_the_range_window_counts_as_a_break():
    """"Entering the break too early -- let the range form fully" is the first
    mistake the lesson names.
    """
    # The first bar runs far above where the second bar's range settles, so a
    # detector that scanned from bar 0 would call it a break of its own range.
    df = _session("2026-01-05", [(100, 108, 100, 107), (100, 101, 99, 100)] + _flat(5))

    for brk in find_opening_range_breaks(df):
        assert brk.break_at > brk.opening_range.formed_at


def test_the_stop_is_the_far_side_of_the_range():
    """"Placing stops inside the range instead of beyond it" is another of the
    four named mistakes, so there is no way to ask for a nearer one.
    """
    brk = find_opening_range_breaks(_breaks_up())[0]

    assert brk.stop == pytest.approx(brk.opening_range.low)
    assert brk.stop < brk.level


def test_a_drifting_break_is_reported_but_not_decisive():
    """"A slow, drifting break is often a fake-out" -- so it is recorded with
    its momentum rather than dropped, and `decisive` is what to filter on.
    """
    df = _session("2026-01-05", _flat(2) + [(100, 100.6, 100, 100.51)] + _flat(22, 100.51))

    breaks = find_opening_range_breaks(df, atr=compute_atr(df, window=3), min_momentum_atr=0.5)

    assert len(breaks) == 1
    assert breaks[0].decisive is False
    assert breaks[0].momentum_atr < 0.5


def test_only_the_first_break_of_a_session_is_reported():
    """A day that breaks up, fails, then breaks down has one opening-range
    story. Reporting each reversal as a fresh breakout would turn a choppy
    session into a run of signals.
    """
    df = _session(
        "2026-01-05",
        _flat(2) + [(100, 103, 100, 102.5), (102, 102, 98, 98.5), (98, 99, 97, 97.5)] + _flat(4, 97.5),
    )

    assert len(find_opening_range_breaks(df)) == 1


# ---------------------------------------------------------------- the failure
def test_a_break_that_closes_back_inside_is_marked_failed():
    """"Failed breakouts become powerful reversal signals themselves" -- so it
    is recorded, not discarded.
    """
    df = _session("2026-01-05", _flat(2) + [(100, 103, 100, 102.5)] + _flat(5))

    brk = find_opening_range_breaks(df)[0]

    assert brk.failed
    assert brk.failed_at > brk.break_at


def test_a_failed_break_implies_the_opposite_trade():
    df = _session("2026-01-05", _flat(2) + [(100, 103, 100, 102.5)] + _flat(5))

    brk = find_opening_range_breaks(df)[0]

    assert brk.direction == "long"
    assert brk.reversal_direction == "short"


def test_a_break_that_holds_is_not_marked_failed():
    brk = find_opening_range_breaks(_breaks_up())[0]

    assert not brk.failed
    assert brk.failed_at is None


def test_sessions_are_handled_independently():
    df = pd.concat([_breaks_up("2026-01-05"), _breaks_up("2026-01-06")])

    assert len(find_opening_ranges(df)) == 2
    assert len({b.date for b in find_opening_range_breaks(df)}) == 2


def test_an_empty_frame_yields_nothing():
    assert find_opening_ranges(pd.DataFrame()) == []
    assert find_opening_range_breaks(pd.DataFrame()) == []


def test_the_range_width_is_reported_in_atr():
    """The measurable half of "Tokyo isn't New York": whether this session
    opened narrow or wide.

    Read on the *second* session, because ATR is not computable inside a
    frame's own warm-up -- the first session of any fetched frame legitimately
    has no width in ATR, and `None` says so rather than inventing one.
    """
    df = pd.concat([_breaks_up("2026-01-05"), _breaks_up("2026-01-06")])

    ranges = find_opening_ranges(df, atr=compute_atr(df, window=3))

    assert ranges[1].width_atr is not None
    assert ranges[1].width_atr > 0


def test_a_break_with_no_usable_atr_is_not_graded_as_drifting():
    """During a frame's ATR warm-up momentum cannot be measured. Reporting 0.0
    would read as "drifted through the edge", and a momentum filter would then
    drop every early session for a reason that has nothing to do with the
    market.
    """
    df = _breaks_up()
    blank = pd.Series(float("nan"), index=df.index)

    brk = find_opening_range_breaks(df, atr=blank, min_momentum_atr=0.5)[0]

    assert brk.momentum_atr is None
    assert brk.decisive is True

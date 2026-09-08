"""The break-and-retest chain, per BigBeluga's BSX write-up.

Frames are built leg by leg rather than by hand, because the chain needs a
whole regime behind it before any of it exists -- a fixture short enough to
type out has no trendline to break.

What these pin is mostly the *distinctions*: touched is not held, a partial
chain reports as partial, and the origin block is the one the shift produced
rather than whichever zone happens to sit nearby. Each of those is a place
where a looser detector would still return something plausible.
"""

import pandas as pd
import pytest

from market_lab.core.break_retest import find_break_retest


def _frame(rows: list[tuple]) -> pd.DataFrame:
    idx = pd.date_range("2026-01-05", periods=len(rows), freq="D")
    opens, highs, lows, closes = zip(*rows)
    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": 1000.0},
        index=idx,
    )


def _leg(start: float, end: float, bars: int, pad: float = 1.0) -> list[tuple]:
    """`bars` candles walking from `start` to `end`."""
    out, price = [], start
    for i in range(bars):
        nxt = start + (end - start) * (i + 1) / bars
        out.append((price, max(price, nxt) + pad, min(price, nxt) - pad, nxt))
        price = nxt
    return out


# A downtrend of lower highs and lower lows -- the regime, and the descending
# line that caps it.
_DOWNTREND = (
    _leg(100, 88, 5) + _leg(88, 96, 4)
    + _leg(96, 80, 5) + _leg(80, 88, 4)
    + _leg(88, 72, 5) + _leg(72, 80, 4)
    + _leg(80, 64, 5)
)
# The break: a rally clean through the line.
_BREAKOUT = _leg(64, 92, 8)


def _full_chain() -> pd.DataFrame:
    """Regime, break, a retrace into the origin block, and a rally away."""
    return _frame(_DOWNTREND + _BREAKOUT + _leg(92, 67, 5) + _leg(67, 104, 9))


def test_the_whole_chain_is_found():
    result = find_break_retest(_full_chain(), max_bars_since_break=200)

    assert result is not None
    assert result.direction == "bullish"
    assert result.regime_breaks >= 2
    assert result.trendline_break is not None
    assert result.shift_event is not None
    assert result.origin_block is not None
    assert result.retested and result.held
    assert result.stage == "held"


def test_a_break_nobody_came_back_to_test_reports_as_such():
    """A real and different statement from "the block held" -- and the one a
    looser detector would blur, since both have a valid break behind them.
    """
    df = _frame(_DOWNTREND + _BREAKOUT + _leg(92, 88, 4) + _leg(88, 104, 8))

    result = find_break_retest(df, max_bars_since_break=200)

    assert result is not None
    assert not result.retested
    assert not result.held
    assert result.stage in ("break", "shift")


def test_a_retest_that_closes_through_the_block_did_not_hold():
    """Touched is not held. `OrderBlock.filled` alone would call this a
    successful retest; it is the setup failing.
    """
    df = _frame(_DOWNTREND + _BREAKOUT + _leg(92, 55, 9) + _leg(55, 58, 4))

    result = find_break_retest(df, max_bars_since_break=200)

    assert result is not None
    assert result.retested
    assert not result.held
    assert result.stage == "retest"


def test_the_origin_block_is_the_one_the_shift_produced():
    """Not the nearest zone by price. `OrderBlock.event_date` is a
    `StructureEvent.date`, so the link is exact rather than inferred -- which
    is the only reason "the block that broke the line" means anything.
    """
    result = find_break_retest(_full_chain(), max_bars_since_break=200)

    assert result.origin_block.event_date == result.shift_event.date


def test_the_shift_is_always_flagged_as_a_proxy():
    """`core.structure` has no MSS label. Reporting a ChoCH as an MSS would
    imply a detector that does not exist.
    """
    result = find_break_retest(_full_chain(), max_bars_since_break=200)

    assert result.shift_is_proxy is True
    assert result.shift_event.label in ("BOS", "ChoCH")


def test_the_invalidation_level_sits_below_price_for_a_bullish_read():
    result = find_break_retest(_full_chain(), max_bars_since_break=200)

    assert result.invalidation is not None
    assert result.invalidation < float(_full_chain()["close"].iloc[-1])


def test_a_stale_break_is_not_a_read_on_now():
    """Unbounded, a chain is found on 97% of the watchlist -- almost every
    chart has some old line it once broke. The staleness bound is what keeps
    the block from firing on everything.
    """
    df = _full_chain()
    assert find_break_retest(df, max_bars_since_break=200) is not None
    assert find_break_retest(df, max_bars_since_break=1) is None


def test_a_regime_that_is_too_short_is_not_a_regime():
    df = _full_chain()

    assert find_break_retest(df, min_regime_breaks=99, max_bars_since_break=200) is None


def test_a_trendless_frame_yields_nothing():
    flat = _frame([(100.0, 100.5, 99.5, 100.0)] * 80)

    assert find_break_retest(flat) is None


def test_empty_and_tiny_frames_yield_nothing():
    assert find_break_retest(_frame([(1.0, 1.0, 1.0, 1.0)] * 3)) is None
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    assert find_break_retest(empty) is None

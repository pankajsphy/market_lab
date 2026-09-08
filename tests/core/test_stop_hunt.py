"""The stop-hunt reversal, per BigBeluga's CRM write-up.

The thing under test is a *distinction*, not a shape: the fake break and the
real one look identical when they print, and only what happened next tells
them apart. So the fixtures come in pairs -- the same chart with and without
the failure -- and the assertions are about which one the detector calls a
stop hunt.
"""

import pandas as pd
import pytest

from market_lab.core.stop_hunt import find_stop_hunt_reversal
from tests.core.test_break_retest import _frame, _leg

# A long decline: five legs down, each recovery lower than the last.
_DECLINE = (
    _leg(200, 176, 5) + _leg(176, 190, 4)
    + _leg(190, 160, 5) + _leg(160, 174, 4)
    + _leg(174, 144, 5) + _leg(144, 158, 4)
    + _leg(158, 128, 5) + _leg(128, 142, 4)
    + _leg(142, 112, 5)
)


def _with_trap() -> pd.DataFrame:
    """The CRM shape: a break up that fails and takes out the lows, then a
    flush, then the real reversal off it.
    """
    return _frame(
        _DECLINE
        + _leg(112, 150, 6)   # the fake break -- up through the prior high
        + _leg(150, 96, 7)    # ...and straight back down through the lows
        + _leg(96, 190, 14)   # the reclaim off the flush
        + _leg(190, 182, 4)
    )


def _without_trap() -> pd.DataFrame:
    """The same decline, reversing cleanly -- no failure in between."""
    return _frame(_DECLINE + _leg(112, 190, 16) + _leg(190, 182, 4))


def test_a_failed_break_before_the_real_one_is_a_stop_hunt():
    result = find_stop_hunt_reversal(_with_trap())

    assert result is not None
    assert result.direction == "bullish"
    assert result.trap_event is not None
    assert result.trap_bars is not None and result.trap_bars > 0
    assert result.flush_price is not None
    assert result.real_date > result.trap_date


def test_a_clean_reversal_is_not_a_stop_hunt():
    """Without the failure this is an ordinary reversal, which
    `core.break_retest` already covers. Measured on the watchlist, dropping
    this test takes the detector from firing on 6% of tickers to 76% -- at
    which point it no longer distinguishes the thing it exists to find.
    """
    assert find_stop_hunt_reversal(_without_trap()) is None


def test_the_flush_is_lower_than_the_fake_break():
    """The failure took out the lows the break was supposed to have ended --
    that is what collected the stops.
    """
    result = find_stop_hunt_reversal(_with_trap())

    assert result.flush_price < result.real_price
    assert result.flush_date > result.trap_date


def test_the_flush_low_anchors_the_invalidation():
    """The source's Protected Low is the level the whole premise was built
    from; a close beneath it says the break was another failure.
    """
    result = find_stop_hunt_reversal(_with_trap())

    assert result.invalidation == pytest.approx(result.flush_price)


def test_the_shift_is_never_called_an_mss():
    result = find_stop_hunt_reversal(_with_trap())

    assert result.shift_is_proxy is True
    assert result.real_event.label in ("BOS", "ChoCH")


def test_a_break_that_fails_much_later_is_not_a_trap():
    """A break that held for a quarter and then gave way is a trend that
    ended, not a hunt. The window is what separates them.
    """
    df = _with_trap()

    assert find_stop_hunt_reversal(df, trap_window=1) is None


def test_a_short_regime_is_not_a_regime():
    assert find_stop_hunt_reversal(_with_trap(), min_regime_breaks=99) is None


def test_a_stale_reversal_is_not_a_turn():
    df = _with_trap()

    assert find_stop_hunt_reversal(df) is not None
    assert find_stop_hunt_reversal(df, max_bars_since_real=1) is None


def test_flat_empty_and_tiny_frames_yield_nothing():
    assert find_stop_hunt_reversal(_frame([(100.0, 100.5, 99.5, 100.0)] * 90)) is None
    assert find_stop_hunt_reversal(_frame([(1.0, 1.0, 1.0, 1.0)] * 5)) is None
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    assert find_stop_hunt_reversal(empty) is None

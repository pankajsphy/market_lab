"""MSS: a change of character that displaced.

The tests that matter here are the ones pinning what an MSS is *not* -- a
drift through a level, a gap pointing the wrong way, a BOS. Without those
the detector is just `detect_structure_events` with a new label, which is
exactly what this repo refused to print for as long as it had no detector.
"""

import pandas as pd
import pytest

from market_lab.core.market_structure_shift import (
    find_structure_shifts,
    latest_shift,
)


def _frame(rows) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=len(rows), freq="B")
    return pd.DataFrame(rows, index=idx,
                        columns=["open", "high", "low", "close"]).assign(volume=1000)


def _downtrend_then(breakout) -> pd.DataFrame:
    """A clean downtrend, then whatever `breakout` does to it.

    The downtrend is what makes the later upside break a ChoCH rather than a
    BOS -- the detector only shifts a trend it can see.
    """
    rows = []
    price = 100.0
    for _ in range(14):
        rows.append([price, price + 0.4, price - 1.6, price - 1.4])
        price -= 1.4
    for _ in range(4):                       # a small bounce to set a swing high
        rows.append([price, price + 1.2, price - 0.2, price + 1.0])
        price += 1.0
    for _ in range(5):                       # back down, leaving that high active
        rows.append([price, price + 0.3, price - 1.3, price - 1.1])
        price -= 1.1
    return _frame(rows + breakout(price))


def _impulsive(price):
    """One large candle straight through, gapping past the prior bar's high."""
    return [
        [price, price + 1.0, price - 0.5, price + 0.8],
        [price + 3.0, price + 12.0, price + 2.8, price + 11.5],   # displacement + FVG
        [price + 12.0, price + 13.0, price + 11.0, price + 12.5],
        [price + 12.5, price + 13.5, price + 12.0, price + 13.0],
    ]


def _drifting(price):
    """The same level taken, one small overlapping candle at a time. No gap,
    no body worth the name."""
    out, p = [], price
    for _ in range(14):
        out.append([p, p + 0.7, p - 0.5, p + 0.55])
        p += 0.55
    return out


# ------------------------------------------------------------- the distinction
def test_an_impulsive_break_is_an_mss():
    shifts = find_structure_shifts(_downtrend_then(_impulsive))

    assert shifts, "no change of character detected at all"
    shift = latest_shift(shifts)
    assert shift.is_mss
    assert shift.label == "MSS"
    assert shift.gap is not None or shift.displacement_atr >= 1.0


def test_a_drift_through_the_same_level_is_only_a_choch():
    """The whole point. A level given up over a fortnight of overlapping bars
    and one taken in a single candle are the same event to a close-only test,
    and are not the same thing."""
    shifts = find_structure_shifts(_downtrend_then(_drifting))

    assert shifts, "no change of character detected at all"
    shift = latest_shift(shifts)
    assert not shift.is_mss
    assert shift.label == "ChoCH"


def test_only_changes_of_character_are_returned():
    """A BOS continues a trend; it cannot shift one. Returning them would
    make every trending leg an MSS candidate."""
    shifts = find_structure_shifts(_downtrend_then(_impulsive))

    assert all(s.direction in ("bullish", "bearish") for s in shifts)
    # The downtrend's own continuation breaks are BOS and must be absent: a
    # bearish event here would be one of them.
    assert all(s.direction == "bullish" for s in shifts)


def test_a_gap_the_wrong_way_is_not_displacement():
    """A bearish imbalance printed near a bullish break is the opposite
    move's evidence. Counting any nearby gap would let a violent rejection
    certify the break it rejected."""
    shifts = find_structure_shifts(_downtrend_then(_drifting))
    shift = latest_shift(shifts)

    assert shift.gap is None


# --------------------------------------------- recorded, deliberately not required
def test_the_sweep_and_the_protection_are_reported_not_required():
    """Which of these belongs in the definition is a measured question, not
    an assertion -- so they are attributes and `is_mss` ignores them. If a
    measurement later earns one a place in the bar, it is already here."""
    shift = latest_shift(find_structure_shifts(_downtrend_then(_impulsive)))

    assert isinstance(shift.swept_before, bool)
    assert isinstance(shift.broke_protected, bool)
    # is_mss is displacement alone.
    assert shift.is_mss == (shift.gap is not None or shift.displacement_atr >= 1.0)


def test_latest_shift_can_filter_to_qualifying_shifts():
    shifts = find_structure_shifts(_downtrend_then(_impulsive))

    assert latest_shift(shifts, mss_only=True) is not None
    assert latest_shift([], mss_only=True) is None


# ------------------------------------------------------------------ degenerate
@pytest.mark.parametrize("frame", [None, pd.DataFrame()])
def test_no_bars_is_no_shifts(frame):
    assert find_structure_shifts(frame) == []


def test_a_trendless_frame_yields_nothing_rather_than_guessing():
    flat = _frame([[100, 100.4, 99.6, 100] for _ in range(40)])

    assert find_structure_shifts(flat) == []

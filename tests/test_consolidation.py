import pandas as pd

from tests.synth import make_bars
from market_lab.scanning.consolidation import find_consolidation_breakouts


def _flat_atr(df, value=1.0):
    return pd.Series(value, index=df.index)


def test_long_breakout_after_tight_rotation():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3),
        (100.3, 100.6, 100.1, 100.4),
        (100.4, 100.7, 100.2, 100.5),
        (100.5, 100.8, 100.3, 100.6),
        (100.6, 101.0, 100.4, 100.7),  # rotation: range 100.0-101.0 (width 1.0 <= 1.5*ATR)
        (100.7, 102.6, 100.6, 102.5),  # breakout: closes 1.5 above range_high -- well past the 1.0*ATR threshold
    ])
    atr = _flat_atr(df)

    [event] = find_consolidation_breakouts(df, atr, min_bars=5, max_range_atr_mult=1.5, breakout_atr_mult=1.0)

    assert event.direction == "long"
    assert event.range_start == df.index[0]
    assert event.range_end == df.index[4]
    assert event.breakout_date == df.index[5]
    assert event.range_high == 101.0
    assert event.range_low == 100.0


def test_short_breakout_after_tight_rotation():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3),
        (100.3, 100.6, 100.1, 100.4),
        (100.4, 100.7, 100.2, 100.5),
        (100.5, 100.8, 100.3, 100.6),
        (100.6, 101.0, 100.4, 100.7),  # rotation: 100.0-101.0
        (100.7, 100.8, 98.5, 98.6),  # breakout: closes well below range_low
    ])
    atr = _flat_atr(df)

    [event] = find_consolidation_breakouts(df, atr, min_bars=5, max_range_atr_mult=1.5, breakout_atr_mult=1.0)

    assert event.direction == "short"
    assert event.range_high == 101.0
    assert event.range_low == 100.0


def test_no_event_when_rotation_continues_without_a_breakout():
    df = make_bars([
        (100.2, 100.5, 100.0, 100.3),
        (100.3, 100.6, 100.1, 100.4),
        (100.4, 100.7, 100.2, 100.5),
        (100.5, 100.8, 100.3, 100.6),
        (100.6, 101.0, 100.4, 100.7),
        (100.7, 100.9, 100.5, 100.6),  # stays inside the rotation's range -- no breakout
    ])
    atr = _flat_atr(df)

    assert find_consolidation_breakouts(df, atr, min_bars=5, max_range_atr_mult=1.5, breakout_atr_mult=1.0) == []


def test_no_event_when_the_range_itself_is_too_wide():
    df = make_bars([
        (95.0, 100.0, 90.0, 96.0),  # already a 10-wide range -- not a tight rotation
        (96.0, 101.0, 91.0, 97.0),
        (97.0, 102.0, 92.0, 98.0),
        (98.0, 103.0, 93.0, 99.0),
        (99.0, 104.0, 94.0, 100.0),
        (100.0, 110.0, 99.0, 109.0),
    ])
    atr = _flat_atr(df)

    assert find_consolidation_breakouts(df, atr, min_bars=5, max_range_atr_mult=1.5, breakout_atr_mult=1.0) == []

import pandas as pd
from market_lab.core.structure import SwingPoint

from tests.synth import make_bars
from market_lab.scanning.structure_ext import classify_swing_strength, find_failed_auctions

# Every fixture below constructs its own swing point manually (rather than
# running structure.find_swings) so the test is only exercising
# classify_swing_strength/find_failed_auctions, not the fractal-pivot finder.


def _flat_atr(df, value=2.0):
    return pd.Series(value, index=df.index)


def test_strong_swing_long_wick_fast_reversal_no_cluster():
    df = make_bars([
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 102.2, 101.2, 101.0),
        (101.0, 101.2, 98.0, 98.5),
        (100.0, 100.5, 97.0, 100.4),  # pivot: swing low, big lower wick
        (100.4, 101.0, 99.8, 99.5),  # close 99.5 -> moved 2.5 >= 1*ATR(2.0)
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.5, 102.5, 103.2),
        (103.2, 104.0, 103.0, 103.8),
        (103.8, 104.5, 103.5, 104.2),
    ])
    swing = SwingPoint(date=df.index[5], type="L", price=97.0)
    atr = _flat_atr(df)

    [result] = classify_swing_strength(df, [swing], atr)

    assert result.wick_ratio > 0.5
    assert result.reversal_bars == 1
    assert result.cluster_count == 0
    assert result.label == "strong"


def test_weak_swing_when_other_bars_share_the_extreme():
    df = make_bars([
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 102.2, 101.2, 101.0),
        (99.0, 99.2, 97.1, 98.0),  # shares the pivot's low (diff 0.1 <= tolerance 0.5)
        (100.0, 100.5, 97.0, 100.4),  # pivot
        (100.4, 101.0, 97.05, 99.5),  # also shares the low (diff 0.05)
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.5, 102.5, 103.2),
        (103.2, 104.0, 103.0, 103.8),
        (103.8, 104.5, 103.5, 104.2),
    ])
    swing = SwingPoint(date=df.index[5], type="L", price=97.0)
    atr = _flat_atr(df)

    [result] = classify_swing_strength(df, [swing], atr)

    assert result.wick_ratio > 0.5
    assert result.reversal_bars == 1
    assert result.cluster_count == 2
    assert result.label == "weak"


def test_weak_swing_when_price_never_reverses_away():
    df = make_bars([
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 102.2, 101.2, 101.0),
        (100.5, 100.7, 99.0, 99.5),
        (100.0, 100.5, 97.0, 100.4),  # pivot
        (100.4, 100.6, 97.8, 97.9),  # moved only 0.9 -- not a fast reversal
        (97.9, 98.2, 97.5, 98.0),
        (98.0, 98.3, 97.6, 98.1),
        (98.1, 98.4, 97.7, 98.2),
        (98.2, 98.5, 97.8, 98.3),
        (98.3, 98.6, 97.9, 98.4),
    ])
    swing = SwingPoint(date=df.index[5], type="L", price=97.0)
    atr = _flat_atr(df)

    [result] = classify_swing_strength(df, [swing], atr)

    assert result.wick_ratio > 0.5
    assert result.reversal_bars is None
    assert result.label == "weak"


def test_failed_auction_when_another_bar_shares_the_exact_low():
    df = make_bars([
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 102.2, 101.2, 101.0),
        (99.0, 99.2, 97.05, 98.0),  # shares the pivot's low within the tight failed-auction tolerance
        (100.0, 100.5, 97.0, 100.4),  # pivot
        (100.4, 101.0, 99.8, 99.5),
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.5, 102.5, 103.2),
        (103.2, 104.0, 103.0, 103.8),
        (103.8, 104.5, 103.5, 104.2),
    ])
    swing = SwingPoint(date=df.index[5], type="L", price=97.0)
    atr = _flat_atr(df)

    [failed] = find_failed_auctions(df, [swing], atr)

    assert failed.type == "L"
    assert failed.price == 97.0
    assert failed.bar_count == 2


def test_no_failed_auction_when_the_low_is_unique():
    df = make_bars([
        (101.0, 101.5, 100.5, 101.2),
        (101.2, 101.8, 100.8, 101.5),
        (101.5, 102.0, 101.0, 101.8),
        (101.8, 102.2, 101.2, 101.0),
        (101.0, 101.2, 98.0, 98.5),
        (100.0, 100.5, 97.0, 100.4),  # pivot, no other nearby bar shares this low
        (100.4, 101.0, 99.8, 99.5),
        (99.5, 102.0, 99.4, 101.8),
        (101.8, 103.0, 101.5, 102.9),
        (102.9, 103.5, 102.5, 103.2),
        (103.2, 104.0, 103.0, 103.8),
        (103.8, 104.5, 103.5, 104.2),
    ])
    swing = SwingPoint(date=df.index[5], type="L", price=97.0)
    atr = _flat_atr(df)

    assert find_failed_auctions(df, [swing], atr) == []

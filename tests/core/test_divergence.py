"""Divergence between price and an oscillator.

The oscillator is supplied by hand throughout rather than computed, so each
test states exactly which disagreement it is checking. Running real RSI over
synthetic bars would make the fixtures argue about Wilder smoothing instead of
about divergence.

What these mostly pin is that the four shapes stay distinct. Regular and
hidden are the same geometry mirrored and argue opposite things, so a detector
that confuses them is worse than one that finds nothing.
"""

import pandas as pd
import pytest

from market_lab.core.divergence import (
    cluster_divergences,
    find_divergences,
    oscillator_series,
)
from market_lab.core.structure import SwingPoint


def _frame(rows: list[tuple]) -> pd.DataFrame:
    idx = pd.date_range("2026-01-05", periods=len(rows), freq="D")
    opens, highs, lows, closes = zip(*rows)
    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": 1000.0},
        index=idx,
    )


def _flat(n: int, price: float = 100.0) -> list[tuple]:
    return [(price, price + 0.5, price - 0.5, price)] * n


def _two_highs(first: float, second: float, gap: int = 12):
    """A frame with two swing highs, plus the swings naming them."""
    rows = _flat(5) + [(100, first, 99, 100)] + _flat(gap) + [(100, second, 99, 100)] + _flat(5)
    df = _frame(rows)
    swings = [
        SwingPoint(date=df.index[3], type="L", price=99.5),
        SwingPoint(date=df.index[5], type="H", price=first),
        SwingPoint(date=df.index[5 + gap // 2], type="L", price=99.5),
        SwingPoint(date=df.index[6 + gap], type="H", price=second),
    ]
    return df, swings


def _two_lows(first: float, second: float, gap: int = 12):
    rows = _flat(5) + [(100, 101, first, 100)] + _flat(gap) + [(100, 101, second, 100)] + _flat(5)
    df = _frame(rows)
    swings = [
        SwingPoint(date=df.index[3], type="H", price=100.5),
        SwingPoint(date=df.index[5], type="L", price=first),
        SwingPoint(date=df.index[5 + gap // 2], type="H", price=100.5),
        SwingPoint(date=df.index[6 + gap], type="L", price=second),
    ]
    return df, swings


def _osc(df, at_first: float, at_second: float, first_i: int, second_i: int):
    values = pd.Series(50.0, index=df.index)
    values.iloc[first_i] = at_first
    values.iloc[second_i] = at_second
    return values


# --------------------------------------------------------------- the four shapes
def test_regular_bearish_is_a_higher_high_the_oscillator_refuses():
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 80.0, 70.0, 5, 18)

    found = find_divergences(df, osc, name="rsi", swings=swings)

    assert len(found) == 1
    assert (found[0].kind, found[0].direction) == ("regular", "bearish")
    assert found[0].reading == "reversal"


def test_regular_bullish_is_a_lower_low_the_oscillator_refuses():
    df, swings = _two_lows(90.0, 80.0)
    osc = _osc(df, 20.0, 30.0, 5, 18)

    found = find_divergences(df, osc, name="rsi", swings=swings)

    assert (found[0].kind, found[0].direction) == ("regular", "bullish")


def test_hidden_bearish_is_a_lower_high_the_oscillator_exceeds():
    df, swings = _two_highs(120.0, 110.0)
    osc = _osc(df, 70.0, 80.0, 5, 18)

    found = find_divergences(df, osc, name="rsi", swings=swings)

    assert (found[0].kind, found[0].direction) == ("hidden", "bearish")
    assert found[0].reading == "continuation"


def test_hidden_bullish_is_a_higher_low_the_oscillator_undercuts():
    df, swings = _two_lows(80.0, 90.0)
    osc = _osc(df, 30.0, 20.0, 5, 18)

    found = find_divergences(df, osc, name="rsi", swings=swings)

    assert (found[0].kind, found[0].direction) == ("hidden", "bullish")


def test_one_pivot_pair_never_yields_both_kinds():
    """They argue opposite things -- reversal against continuation -- so a
    pair producing both would make the output meaningless.
    """
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 80.0, 70.0, 5, 18)

    kinds = {d.kind for d in find_divergences(df, osc, name="rsi", swings=swings)}

    assert len(kinds) == 1


# ------------------------------------------------------------------- rejection
def test_an_oscillator_that_agrees_with_price_is_not_a_divergence():
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 70.0, 80.0, 5, 18)  # both rising

    assert find_divergences(df, osc, name="rsi", swings=swings) == []


def test_pivots_too_close_together_are_rejected():
    """Two highs a few bars apart are one wiggle, and every wiggle would
    otherwise produce a divergence.
    """
    df, swings = _two_highs(110.0, 120.0, gap=2)
    osc = _osc(df, 80.0, 70.0, 5, 8)

    assert find_divergences(df, osc, name="rsi", swings=swings) == []


def test_pivots_too_far_apart_are_rejected():
    df, swings = _two_highs(110.0, 120.0, gap=12)
    osc = _osc(df, 80.0, 70.0, 5, 18)

    assert find_divergences(df, osc, name="rsi", swings=swings, max_bars_apart=5) == []


def test_kinds_filters_rather_than_the_caller():
    df, swings = _two_highs(120.0, 110.0)
    osc = _osc(df, 70.0, 80.0, 5, 18)  # hidden bearish

    assert find_divergences(df, osc, name="rsi", swings=swings, kinds=("regular",)) == []


def test_a_nan_oscillator_value_is_skipped_not_treated_as_zero():
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 80.0, 70.0, 5, 18)
    osc.iloc[18] = float("nan")

    assert find_divergences(df, osc, name="rsi", swings=swings) == []


# ------------------------------------------------------- reporting and clusters
def test_the_confirmation_lag_is_reported():
    """`find_swings` centres its window, so the second leg is only visible
    some bars after it printed. A caller must be able to say how stale it is.
    """
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 80.0, 70.0, 5, 18)

    found = find_divergences(df, osc, name="rsi", swings=swings)

    assert found[0].bars_since == len(df) - 1 - 18


def test_flow_oscillators_get_the_order_flow_vocabulary():
    """On CVD a regular divergence is exhaustion and a hidden one absorption
    -- same shapes, a different claim.
    """
    df, swings = _two_highs(110.0, 120.0)
    regular = find_divergences(df, _osc(df, 80.0, 70.0, 5, 18), name="cvd", swings=swings)
    df2, swings2 = _two_highs(120.0, 110.0)
    hidden = find_divergences(df2, _osc(df2, 70.0, 80.0, 5, 18), name="cvd", swings=swings2)

    assert regular[0].reading == "exhaustion"
    assert hidden[0].reading == "absorption"


def test_clusters_group_oscillators_agreeing_on_the_same_pivot_pair():
    """Agreement is the number worth reading: measured on the watchlist, 38%
    of divergences appear on one oscillator alone and only 9% on five or
    more.
    """
    df, swings = _two_highs(110.0, 120.0)
    osc = _osc(df, 80.0, 70.0, 5, 18)
    found = []
    for name in ("rsi", "macd", "mfi"):
        found += find_divergences(df, osc, name=name, swings=swings)

    clusters = cluster_divergences(found)

    assert len(clusters) == 1
    assert clusters[0].agreement == 3
    assert clusters[0].oscillators == ["macd", "mfi", "rsi"]


def test_different_pivot_pairs_are_not_treated_as_agreement():
    """Two oscillators diverging on different swings are two observations,
    not confluence.
    """
    df, swings = _two_highs(110.0, 120.0)
    a = find_divergences(df, _osc(df, 80.0, 70.0, 5, 18), name="rsi", swings=swings)
    b = [d for d in a]
    b[0] = type(b[0])(**{**b[0].__dict__, "oscillator": "macd", "recent_date": df.index[17]})

    assert len(cluster_divergences(a + b)) == 2


# ------------------------------------------------------------------- adapters
@pytest.mark.parametrize("name", ["rsi", "macd", "cvd", "obv", "stoch", "mfi"])
def test_every_named_oscillator_can_be_computed(name):
    df = _frame([(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(60)])

    series = oscillator_series(df, name)

    assert series is not None
    assert len(series) == len(df)


def test_an_unknown_oscillator_is_none_rather_than_an_error():
    df = _frame(_flat(30))

    assert oscillator_series(df, "not_an_oscillator") is None


def test_empty_and_swingless_frames_yield_nothing():
    df = _frame(_flat(30))
    assert find_divergences(df, pd.Series(50.0, index=df.index), name="rsi") == []
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    assert find_divergences(empty, pd.Series(dtype=float), name="rsi") == []

import pandas as pd

from market_lab.core.patterns.fvg_engulfing import quantify_fvg_and_engulfing


def _series(values, idx):
    return pd.Series(values, index=idx)


def test_bullish_gap_scored_on_the_completing_bar():
    # Candle 0 (index 0): high=101. Candle 1 (index 1): irrelevant middle bar.
    # Candle 2 (index 2): low=103.5 -- gap of 2.5 between candle 0's high and
    # candle 2's low, matching core.pd_array.find_fair_value_gaps' own
    # bullish condition (next_low > prev_high).
    idx = pd.date_range("2026-01-01", periods=5, freq="D")
    open_ = _series([100.0, 101.0, 104.0, 104.5, 105.0], idx)
    high = _series([101.0, 103.0, 106.0, 106.5, 107.0], idx)
    low = _series([99.0, 100.5, 103.5, 104.0, 104.5], idx)
    close = _series([100.5, 102.5, 105.5, 105.0, 106.0], idx)

    out = quantify_fvg_and_engulfing(open_, high, low, close, atr_period=3)

    # The gap is scored on the 3rd candle (index 2) -- the bar whose own
    # low/high is what `low - high.shift(2)` would compare, i.e. the bar
    # one position after the gap's middle candle.
    assert out["bullish_fvg_value"].iloc[2] > 0
    assert out["bearish_fvg_value"].iloc[2] == 0
    # Value matches the raw price gap (high[0]=101.0, low[2]=103.5),
    # normalized by ATR -- not just "some positive number".
    expected = (103.5 - 101.0) / out["atr"].iloc[2]
    assert out["bullish_fvg_value"].iloc[2] == expected
    assert out["bullish_fvg_value"].iloc[0] == 0
    assert out["bullish_fvg_value"].iloc[1] == 0


def test_bearish_gap_scored_on_the_completing_bar():
    idx = pd.date_range("2026-01-01", periods=5, freq="D")
    open_ = _series([105.0, 104.0, 101.0, 100.5, 100.0], idx)
    high = _series([106.0, 104.5, 101.5, 101.0, 100.5], idx)
    low = _series([104.0, 102.0, 100.0, 99.5, 99.0], idx)
    close = _series([105.5, 102.5, 100.5, 100.0, 99.5], idx)

    out = quantify_fvg_and_engulfing(open_, high, low, close, atr_period=3)

    assert out["bearish_fvg_value"].iloc[2] > 0
    assert out["bullish_fvg_value"].iloc[2] == 0


def test_no_gap_produces_zero_everywhere():
    idx = pd.date_range("2026-01-01", periods=6, freq="D")
    flat = _series([100.0] * 6, idx)
    out = quantify_fvg_and_engulfing(flat + 0.1, flat + 0.2, flat - 0.2, flat, atr_period=3)

    assert (out["bullish_fvg_value"] == 0).all()
    assert (out["bearish_fvg_value"] == 0).all()

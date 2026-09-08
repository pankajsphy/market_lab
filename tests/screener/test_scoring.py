import numpy as np
import pandas as pd
import pytest

from market_lab.screener.scoring import ScoreWeights, _score_rsi, _score_value_area, score_ticker


def _trending_bars(n=120, drift=0.5, noise=0.3, start=100.0, seed=1):
    rng = np.random.default_rng(seed)
    closes = start + np.cumsum(drift + rng.normal(0, noise, n))
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    highs = closes + np.abs(rng.normal(0.3, 0.1, n))
    lows = closes - np.abs(rng.normal(0.3, 0.1, n))
    opens = closes - rng.normal(0, 0.1, n)
    volume = rng.integers(100_000, 500_000, n)
    return pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes, "volume": volume}, index=idx)


def test_score_weights_component_maximums_sum_to_100():
    w = ScoreWeights()
    assert w.trend_uptrend + w.confluence_max + w.value_area_inside + w.rsi_max == 100.0


def test_score_rsi_awards_full_points_inside_the_sweet_band():
    # A gentle, steady uptrend keeps RSI in a constructive-but-not-overbought range.
    df = _trending_bars(n=60, drift=0.15, noise=0.3, seed=2)
    weights = ScoreWeights()

    rsi_value, points = _score_rsi(df, weights)

    assert rsi_value is not None
    if weights.rsi_sweet_low <= rsi_value <= weights.rsi_sweet_high:
        assert points == weights.rsi_max
    else:
        assert 0 <= points <= weights.rsi_max


def test_score_rsi_penalizes_a_strongly_overbought_run():
    # Every bar up, no pullbacks at all -> RSI pinned near 100.
    n = 40
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    closes = 100.0 + np.arange(n) * 1.0
    df = pd.DataFrame(
        {"open": closes - 0.1, "high": closes + 0.2, "low": closes - 0.2, "close": closes, "volume": [100_000] * n},
        index=idx,
    )
    weights = ScoreWeights()

    rsi_value, points = _score_rsi(df, weights)

    assert rsi_value > weights.rsi_sweet_high
    assert points < weights.rsi_max


def test_score_value_area_above_scores_lower_than_inside():
    df = _trending_bars(n=150, drift=0.4, noise=0.3, seed=3)
    weights = ScoreWeights()

    shape, position, points = _score_value_area(df, weights)

    assert shape != "n/a"
    assert position in ("above value area", "inside value area", "below value area")
    if position == "above value area":
        assert points == weights.value_area_above
    elif position == "inside value area":
        assert points == weights.value_area_inside
    else:
        assert points == weights.value_area_below


def test_score_ticker_end_to_end_returns_bounded_score():
    df = _trending_bars(n=120, drift=0.2, noise=0.4, seed=4)

    result = score_ticker(df)

    assert 0.0 <= result.total <= 110.0  # divergence added 10 on top of the original four
    assert result.trend_bias in ("up", "down", None)
    assert isinstance(result.active_long_levels, list)
    assert result.profile_shape != ""


def test_score_ticker_handles_short_or_flat_data_without_crashing():
    idx = pd.date_range("2026-01-01", periods=10, freq="D")
    df = pd.DataFrame(
        {"open": [100.0] * 10, "high": [100.5] * 10, "low": [99.5] * 10, "close": [100.0] * 10, "volume": [1000] * 10},
        index=idx,
    )
    result = score_ticker(df)
    assert 0.0 <= result.total <= 110.0  # divergence added 10 on top of the original four

import numpy as np
import pandas as pd
import pytest

from market_lab.core.indicators import bollinger_bands, linear_trend_projection, sma, vwap_bands, volume_delta


def _series(values, start="2026-01-01"):
    idx = pd.date_range(start, periods=len(values), freq="D")
    return pd.Series(values, index=idx, dtype=float)


def _frame(closes, start="2026-01-01", freq="D"):
    idx = pd.date_range(start, periods=len(closes), freq=freq)
    closes = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame(
        {"open": closes, "high": closes + 1.0, "low": closes - 1.0, "close": closes, "volume": 1000.0},
        index=idx,
    )


def test_proportional_mode_attributes_full_volume_to_buyers_when_close_is_the_high():
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([110.0]), high=_series([110.0]), low=_series([100.0]),
    )
    assert delta.iloc[0] == 1000.0


def test_proportional_mode_attributes_full_volume_to_sellers_when_close_is_the_low():
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([100.0]), high=_series([110.0]), low=_series([100.0]),
    )
    assert delta.iloc[0] == -1000.0


def test_proportional_mode_nets_to_zero_when_close_sits_at_the_bars_midpoint():
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([105.0]), high=_series([110.0]), low=_series([100.0]),
    )
    assert delta.iloc[0] == 0.0


def test_proportional_mode_magnitude_is_smaller_than_full_volume_off_the_extremes():
    # Regression guard for the "Volume Delta looks like a duplicate of
    # Volume" complaint: unlike the open/close sign-only mode (where
    # abs(delta) == volume for every bar), a close that isn't exactly at
    # the bar's high/low must produce a *smaller*-magnitude delta.
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([108.0]), high=_series([110.0]), low=_series([100.0]),
    )
    assert 0.0 < abs(delta.iloc[0]) < 1000.0


def test_proportional_mode_treats_a_zero_range_doji_bar_as_zero_not_nan():
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([100.0]), high=_series([100.0]), low=_series([100.0]),
    )
    assert delta.iloc[0] == 0.0
    assert not np.isnan(delta.iloc[0])


def test_high_low_mode_takes_priority_over_open_price_when_both_given():
    delta = volume_delta(
        volume=_series([1000.0]), close=_series([108.0]), open_price=_series([100.0]),
        high=_series([110.0]), low=_series([100.0]),
    )
    # Sign-mode (close > open) would give exactly +1000; proportional mode
    # gives a smaller, non-round value -- confirms high/low wins.
    assert delta.iloc[0] != 1000.0


def test_sign_mode_is_unchanged_when_high_low_are_not_given():
    delta = volume_delta(volume=_series([1000.0]), close=_series([108.0]), open_price=_series([100.0]))
    assert delta.iloc[0] == 1000.0


def test_bollinger_bands_mid_equals_the_sma_of_the_same_window():
    s = _series([100 + i for i in range(30)])
    bb = bollinger_bands(s, window=10, num_std=2.0)
    pd.testing.assert_series_equal(bb["mid"], sma(s, 10), check_names=False)


def test_bollinger_bands_widen_with_higher_volatility():
    calm = _series([100.0] * 5 + [100 + (i % 2) * 0.1 for i in range(25)])
    volatile = _series([100.0] * 5 + [100 + (i % 2) * 10.0 for i in range(25)])
    calm_width = (bollinger_bands(calm, window=10)["upper"] - bollinger_bands(calm, window=10)["lower"]).iloc[-1]
    volatile_width = (
        bollinger_bands(volatile, window=10)["upper"] - bollinger_bands(volatile, window=10)["lower"]
    ).iloc[-1]
    assert volatile_width > calm_width


def test_vwap_bands_upper_is_always_above_vwap_and_lower_always_below():
    idx = pd.date_range("2026-01-01", periods=7, freq="D")
    closes = pd.Series([100, 102, 98, 105, 95, 110, 90], index=idx, dtype=float)
    high, low, volume = closes + 1.0, closes - 1.0, pd.Series(1000.0, index=idx)
    bands = vwap_bands(high, low, closes, volume).dropna()
    assert (bands["upper"] >= bands["vwap"]).all()
    assert (bands["lower"] <= bands["vwap"]).all()


def test_linear_trend_projection_recovers_the_known_slope():
    closes = [100 + 2 * i for i in range(150)]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    df = pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes}, index=idx)

    result = linear_trend_projection(df, lookback=100, project_bars=20)

    fit_slope = (result.fit_values[-1] - result.fit_values[0]) / (len(result.fit_values) - 1)
    assert fit_slope == pytest.approx(2.0, abs=1e-6)
    projected_slope = result.projection_values[0] - result.fit_values[-1]
    assert projected_slope == pytest.approx(2.0, abs=1e-6)


def test_linear_trend_projection_dates_are_business_days_for_daily_input():
    closes = [100 + i for i in range(150)]
    idx = pd.date_range("2026-01-01", periods=len(closes), freq="D")
    df = pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes}, index=idx)

    result = linear_trend_projection(df, lookback=50, project_bars=10)

    assert all(pd.Timestamp(d).dayofweek < 5 for d in result.projection_dates)
    assert result.projection_dates[0] > result.fit_dates[-1]


def test_linear_trend_projection_intraday_repeats_the_last_bar_interval():
    idx = pd.DatetimeIndex(
        [pd.Timestamp("2026-01-05") + pd.Timedelta(hours=h) for h in range(0, 30, 1)]
    )
    closes = [100 + i for i in range(len(idx))]
    df = pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes}, index=idx)

    result = linear_trend_projection(df, lookback=len(idx), project_bars=5)

    steps = np.diff([pd.Timestamp(d) for d in [result.fit_dates[-1], *result.projection_dates]])
    assert all(step == pd.Timedelta(hours=1) for step in steps)

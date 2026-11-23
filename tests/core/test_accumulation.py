"""Accumulation readings, and the two corrections to the script they came from:
an unfinished session is dropped, and a 20-session window is 20 sessions."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from market_lab.core import accumulation as acc
from tests.synth import make_bars


def test_clv_is_plus_one_at_the_high_minus_one_at_the_low_and_zero_without_range():
    bars = make_bars([(10, 12, 8, 12), (10, 12, 8, 8), (10, 12, 8, 10), (10, 10, 10, 10)])
    assert acc.clv(bars).tolist() == [1.0, -1.0, 0.0, 0.0]


def test_cmf_weights_close_location_by_volume():
    # Two days: closed at the high on 300 shares, at the low on 100.
    bars = make_bars([(10, 12, 8, 12, 300), (10, 12, 8, 8, 100)])
    assert acc.chaikin_money_flow(bars, window=2).iloc[-1] == pytest.approx((300 - 100) / 400)


def test_up_down_volume_compares_with_the_previous_close_not_the_open():
    # Day 2 gaps down and recovers intraday (green candle) but closes below day 1: a down day.
    bars = make_bars([(10, 10, 10, 10, 0), (8, 9.5, 8, 9, 500), (9, 11, 9, 11, 200)])
    assert acc.up_down_volume_ratio(bars, window=2).iloc[-1] == pytest.approx(200 / 500)


def test_a_twenty_session_return_spans_twenty_sessions():
    closes = [100.0 + i for i in range(25)]
    bars = make_bars([(c, c, c, c) for c in closes])
    assert acc.window_return(bars["close"], 20).iloc[-1] == pytest.approx(closes[-1] / closes[-21] - 1)


def test_volume_contraction_is_short_average_over_long_average():
    bars = make_bars([(10, 10, 10, 10, v) for v in [100] * 15 + [50] * 5])
    assert acc.volume_contraction(bars, 5, 20).iloc[-1] == pytest.approx(50 / 87.5)


def _sydney_day(day: str, n: int = 3) -> pd.DataFrame:
    idx = pd.date_range(end=day, periods=n, freq="D", tz="Australia/Sydney")
    return pd.DataFrame({"open": 1., "high": 1., "low": 1., "close": 1., "volume": 1.}, index=idx)


def test_an_asx_session_still_trading_is_dropped():
    bars = _sydney_day("2026-11-23")
    at = datetime(2026, 11, 23, 3, 31, tzinfo=timezone.utc)          # 14:31 in Sydney
    assert acc.completed_sessions(bars, "LTR.AX", now=at).index[-1].day == 22


def test_an_asx_session_counts_once_the_closing_auction_has_matched():
    bars = _sydney_day("2026-11-23")
    at = datetime(2026, 11, 23, 5, 20, tzinfo=timezone.utc)          # 16:20 in Sydney
    assert acc.completed_sessions(bars, "LTR.AX", now=at).index[-1].day == 23


def test_a_us_session_is_read_on_new_york_dates_from_a_naive_index():
    idx = pd.date_range(end="2026-11-20", periods=3, freq="D")       # naive, exchange time (OpenD)
    bars = pd.DataFrame({"close": 1.}, index=idx)
    during = datetime(2026, 11, 20, 18, 0, tzinfo=timezone.utc)      # 13:00 New York
    after = datetime(2026, 11, 20, 21, 30, tzinfo=timezone.utc)      # 16:30 New York
    assert acc.completed_sessions(bars, "AAPL", now=during).index[-1].day == 19
    assert acc.completed_sessions(bars, "AAPL", now=after).index[-1].day == 20


def test_relative_return_lines_up_bars_from_different_zones_by_trading_day():
    stock = pd.Series(np.linspace(100, 130, 30), index=pd.date_range("2026-01-01", periods=30, tz="Australia/Sydney"))
    bench = pd.Series(np.linspace(100, 110, 30), index=pd.date_range("2026-01-01", periods=30))
    rel = acc.relative_return(stock, bench, 20).iloc[-1]
    assert rel["stock"] == pytest.approx(stock.iloc[-1] / stock.iloc[-21] - 1)
    assert rel["spread"] == pytest.approx(rel["stock"] - (bench.iloc[-1] / bench.iloc[-21] - 1))


def test_read_ranks_each_reading_within_the_past_year():
    rng = np.random.default_rng(3)
    closes = 100 * np.exp(np.cumsum(rng.normal(0, .02, 300)))
    rows = [(c, c * 1.01, c * .99, c, float(v)) for c, v in zip(closes, rng.integers(1e5, 1e6, 300))]
    bars = make_bars(rows)
    out = acc.read(bars, bars.assign(close=bars["close"] * 0 + 50))
    assert out["sessions"] == 300 and out["window"] == 20
    for name in ("clv", "cmf", "up_down_volume", "volume_contraction", "stock_return", "relative_return"):
        assert 0 <= out["readings"][name]["percentile"] <= 100
    assert out["readings"]["benchmark_return"]["value"] == pytest.approx(0)


def test_read_refuses_too_few_sessions():
    with pytest.raises(ValueError, match="completed sessions"):
        acc.read(make_bars([(1, 1, 1, 1)] * 10))

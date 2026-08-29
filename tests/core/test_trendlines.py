import pandas as pd
import pytest

from market_lab.core.trendlines import find_swing_trendlines


def _bars(values: list[float], *, on_high: bool) -> pd.DataFrame:
    """OHLCV fixture where either `high` or `low` carries the given values
    (the other side is a flat offset), so each test isolates exactly one
    side's hull.
    """
    idx = pd.date_range("2026-01-01", periods=len(values), freq="D")
    series = pd.Series(values, index=idx, dtype=float)
    if on_high:
        high, low = series, series - 20.0
    else:
        high, low = series + 20.0, series
    close = (high + low) / 2.0
    return pd.DataFrame({"open": close, "high": high, "low": low, "close": close, "volume": 1000.0}, index=idx)


def _line(df, kind):
    return next(line for line in find_swing_trendlines(df) if line.kind == kind)


# Three lows at indices 5/15/25 (90 -> 95 -> 100) lying exactly on one line,
# so the lower hull collapses them into a single edge spanning 5..25 -- the
# widest available, beating the short edges on the way down into index 5.
_RISING_LOWS = [
    130, 130, 110, 100, 95, 90, 95, 100, 110, 130,
    130, 130, 115, 105, 100, 95, 100, 105, 115, 130,
    130, 130, 120, 110, 105, 100, 105, 110, 120, 130,
    130,
]

# Mirror image on the highs: 110 -> 105 -> 100 at the same indices.
_FALLING_HIGHS = [
    70, 70, 90, 100, 105, 110, 105, 100, 90, 70,
    70, 70, 85, 95, 100, 105, 100, 95, 85, 70,
    70, 70, 80, 90, 95, 100, 95, 90, 80, 70,
    70,
]


def test_support_joins_the_lowest_lows_and_extends_to_the_last_bar():
    df = _bars(_RISING_LOWS, on_high=False)

    support = _line(df, "support")

    assert support.start_date == df.index[5]
    assert support.start_price == pytest.approx(90.0)
    assert support.end_date == df.index[-1]
    slope = (100.0 - 90.0) / (25 - 5)
    assert support.end_price == pytest.approx(90.0 + slope * (30 - 5))


def test_resistance_joins_the_highest_highs_and_extends_to_the_last_bar():
    df = _bars(_FALLING_HIGHS, on_high=True)

    resistance = _line(df, "resistance")

    assert resistance.start_date == df.index[5]
    assert resistance.start_price == pytest.approx(110.0)
    assert resistance.end_date == df.index[-1]
    slope = (100.0 - 110.0) / (25 - 5)
    assert resistance.end_price == pytest.approx(110.0 + slope * (30 - 5))


def test_no_low_ever_falls_below_the_support_line():
    # The defining property, and the one the previous implementation broke:
    # it only checked between the two anchors, then extended the line past
    # them -- which let "support" end up above current price.
    df = _bars(_RISING_LOWS, on_high=False)

    support = _line(df, "support")

    a = df.index.get_loc(support.start_date)
    slope = (support.end_price - support.start_price) / (len(df) - 1 - a)
    for k in range(a, len(df)):
        assert df["low"].iloc[k] >= support.start_price + slope * (k - a) - 1e-9


def test_no_high_ever_rises_above_the_resistance_line():
    df = _bars(_FALLING_HIGHS, on_high=True)

    resistance = _line(df, "resistance")

    a = df.index.get_loc(resistance.start_date)
    slope = (resistance.end_price - resistance.start_price) / (len(df) - 1 - a)
    for k in range(a, len(df)):
        assert df["high"].iloc[k] <= resistance.start_price + slope * (k - a) + 1e-9


def test_support_never_slopes_downwards():
    # Support joins successively higher lows. Lows that only ever fall have
    # no such pair, so no support line is offered rather than a falling one.
    falling = [100 - i for i in range(30)]
    df = _bars(falling, on_high=False)

    assert [line.kind for line in find_swing_trendlines(df)] == ["resistance"]


def test_resistance_never_slopes_upwards():
    rising = [100 + i for i in range(30)]
    df = _bars(rising, on_high=True)

    assert [line.kind for line in find_swing_trendlines(df)] == ["support"]


def test_resistance_joins_highs_in_decreasing_order():
    df = _bars(_FALLING_HIGHS, on_high=True)

    resistance = _line(df, "resistance")

    assert resistance.end_price < resistance.start_price
    # Anchored on the highest high, joining the next highest after it.
    assert resistance.start_price == pytest.approx(df["high"].max())


def test_support_joins_lows_in_increasing_order():
    df = _bars(_RISING_LOWS, on_high=False)

    support = _line(df, "support")

    assert support.end_price > support.start_price
    assert support.start_price == pytest.approx(df["low"].min())


@pytest.mark.parametrize(
    "values,on_high,kind",
    [(_RISING_LOWS, False, "support"), (_FALLING_HIGHS, True, "resistance")],
)
def test_lines_are_anchored_on_the_extreme_even_when_a_later_edge_spans_wider(values, on_high, kind):
    # Selecting the *widest* qualifying hull edge instead of the first one
    # anchored the line a little inside the extreme (e.g. resistance starting
    # at 7.37 on a chart whose highest high was 7.55).
    df = _bars(values, on_high=on_high)

    line = _line(df, kind)

    extreme = df["low"].min() if kind == "support" else df["high"].max()
    assert line.start_price == pytest.approx(extreme)


def test_flat_series_gives_horizontal_support_and_resistance():
    idx = pd.date_range("2026-01-01", periods=20, freq="D")
    df = pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}, index=idx,
    )

    lines = {line.kind: line for line in find_swing_trendlines(df)}

    assert lines["support"].start_price == pytest.approx(99.0)
    assert lines["support"].end_price == pytest.approx(99.0)
    assert lines["resistance"].start_price == pytest.approx(101.0)
    assert lines["resistance"].end_price == pytest.approx(101.0)


def test_empty_frame_produces_no_trendlines():
    assert find_swing_trendlines(pd.DataFrame()) == []


@pytest.mark.parametrize(
    "values,on_high",
    [(_RISING_LOWS, False), (_FALLING_HIGHS, True), ([10 + i for i in range(60)] + [20] * 5, True)],
)
def test_lines_always_land_inside_the_charts_price_range(values, on_high):
    # Guaranteed by the slope constraint rather than by clipping: a rising
    # support line extended forward stays below the hull (so under every
    # later low) yet can't dip beneath the lowest low. Matters because
    # Plotly autoscales y to fit every trace, so an out-of-band line would
    # stretch the axis and squash the candlesticks.
    df = _bars(values, on_high=on_high)
    floor, ceiling = df["low"].min(), df["high"].max()

    lines = find_swing_trendlines(df)

    assert lines, "fixture should yield at least one line"
    for line in lines:
        for price in (line.start_price, line.end_price):
            assert floor - 1e-9 <= price <= ceiling + 1e-9


def test_lines_extend_to_the_last_bar():
    df = _bars(_RISING_LOWS, on_high=False)

    assert _line(df, "support").end_date == df.index[-1]

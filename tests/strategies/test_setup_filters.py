"""Context filters.

Two things are checked for each: that it drops what it should keep out, and
that every survivor is tagged with the filter's name (the tag is how the
reason a level was kept travels into the results table).

The causality tests matter most. A filter judging a level on the finished
chart rather than on what was knowable at the level's own bar would raise
every measured hit rate for a reason that has nothing to do with the setup.
"""

import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.structure import analyze_structure, current_bias
from market_lab.strategies.setups import filters
from market_lab.strategies.trade_level import TradeLevel
from tests.synth import make_bars, make_intraday_bars


def _level(timestamp, price, direction):
    return TradeLevel(timestamp=timestamp, price=price, direction=direction, setup_kind="test")


@pytest.fixture
def ranging():
    """A clean 90-110 range, so premium/discount is unambiguous."""
    rows = []
    price = 100.0
    for target in (110.0, 90.0, 110.0, 90.0, 105.0):
        step = (target - price) / 5
        for _ in range(5):
            nxt = price + step
            rows.append((price, max(price, nxt) + 0.2, min(price, nxt) - 0.2, nxt))
            price = nxt
    df = make_bars(rows)
    return df, compute_atr(df, window=5)


# ---------------------------------------------------------------------------
# pd_zone
# ---------------------------------------------------------------------------


def test_pd_zone_keeps_longs_in_discount_and_drops_longs_in_premium(ranging):
    df, _ = ranging
    late = df.index[-1]

    kept = filters.pd_zone(df, [_level(late, 92.0, "long"), _level(late, 108.0, "long")], swing_lookback=2)

    assert [lv.price for lv in kept] == [92.0]
    assert kept[0].confluences == ["pd_zone"]


def test_pd_zone_keeps_shorts_in_premium(ranging):
    df, _ = ranging
    late = df.index[-1]

    kept = filters.pd_zone(df, [_level(late, 108.0, "short"), _level(late, 92.0, "short")], swing_lookback=2)

    assert [lv.price for lv in kept] == [108.0]


def test_pd_zone_drops_a_level_from_before_any_swing_was_confirmed(ranging):
    """A swing is only confirmed `swing_lookback` bars after its own bar, so a
    level on bar 0 has no dealing range to be judged against yet."""
    df, _ = ranging

    assert filters.pd_zone(df, [_level(df.index[0], 92.0, "long")], swing_lookback=2) == []


# ---------------------------------------------------------------------------
# trend_matrix
# ---------------------------------------------------------------------------


def test_trend_matrix_keeps_only_levels_agreeing_with_the_trend(ranging):
    df, _ = ranging
    late = df.index[-1]

    longs = filters.trend_matrix(df, [_level(late, 100.0, "long")], ms_len=3)
    shorts = filters.trend_matrix(df, [_level(late, 100.0, "short")], ms_len=3)

    # Whichever way the matrix reads that bar, exactly one side survives.
    assert len(longs) + len(shorts) == 1
    assert all(lv.confluences == ["trend_matrix"] for lv in longs + shorts)


# ---------------------------------------------------------------------------
# htf_bias
# ---------------------------------------------------------------------------


def test_htf_bias_uses_only_higher_timeframe_bars_that_already_closed():
    df = make_bars([(100.0, 101.0, 99.0, 100.0)] * 30, freq="D")
    # A higher-timeframe frame whose structure only turns bullish at the end.
    htf = make_bars([
        (100, 101, 95, 96), (96, 97, 90, 91), (91, 96, 90, 95),
        (95, 92, 85, 86), (86, 110, 85, 108), (108, 112, 100, 110),
    ], freq="W")

    early = filters.htf_bias(df, [_level(df.index[0], 100.0, "long")], htf_df=htf)

    # The first daily bar predates every higher-timeframe event, so there is
    # no bias yet to agree with -- it must not borrow one from later.
    assert early == []


def test_htf_bias_keeps_the_direction_the_higher_timeframe_agrees_with():
    """Regression. This compared the bias against "bullish", but
    `core.structure.current_bias` returns "up"/"down" -- so the test was
    always false and the filter silently kept every short and dropped every
    long, whatever the higher timeframe was doing. Neither existing test
    asserted on direction under a known bias, which is why it survived.
    """
    df = make_bars([(100.0, 101.0, 99.0, 100.0)] * 30, freq="D")
    # Higher-timeframe structure that breaks decisively upward.
    rows, price = [], 100.0
    for target in (90.0, 95.0, 85.0, 110.0, 100.0, 125.0):
        step = (target - price) / 6
        for _ in range(6):
            nxt = price + step
            rows.append((price, max(price, nxt) + 0.5, min(price, nxt) - 0.5, nxt))
            price = nxt
    htf = make_bars(rows, freq="W")
    _, events = analyze_structure(htf, lookback=3)
    assert current_bias(events) == "up"

    # After every higher-timeframe event, so there is a bias to agree with.
    at = htf.index[-1] + pd.Timedelta(days=1)
    kept = filters.htf_bias(
        df, [_level(at, 100.0, "long"), _level(at, 100.0, "short")], htf_df=htf,
    )

    assert [lv.direction for lv in kept] == ["long"]


def test_htf_bias_returns_nothing_without_a_higher_timeframe_frame(ranging):
    df, _ = ranging

    assert filters.htf_bias(df, [_level(df.index[-1], 100.0, "long")], htf_df=pd.DataFrame()) == []


# ---------------------------------------------------------------------------
# volume_node
# ---------------------------------------------------------------------------


def test_volume_node_keeps_a_level_at_the_heavy_volume_price(ranging):
    df, atr = ranging
    late = df.index[-1]
    poc_area = float(df["close"].iloc[-20:].median())

    kept = filters.volume_node(
        df, [_level(late, poc_area, "long"), _level(late, 1000.0, "long")],
        window_bars=20, tolerance_atr=5.0, atr=atr,
    )

    assert [lv.price for lv in kept] == [poc_area]
    assert kept[0].confluences == ["volume_node"]


def test_volume_node_drops_a_level_without_enough_history_behind_it(ranging):
    df, atr = ranging

    assert filters.volume_node(df, [_level(df.index[2], 100.0, "long")], window_bars=20, atr=atr) == []


# ---------------------------------------------------------------------------
# session_time
# ---------------------------------------------------------------------------


def test_session_time_drops_the_open_and_close_bars():
    df = make_intraday_bars([[(100.0, 101.0, 99.0, 100.0)] * 5] * 2)
    levels = [_level(ts, 100.0, "long") for ts in df.index]

    kept = filters.session_time(df, levels, skip_open_bars=1, skip_close_bars=1)

    assert len(kept) == 6  # 5 bars/session, minus the first and last of each
    assert df.index[0] not in {lv.timestamp for lv in kept}
    assert df.index[4] not in {lv.timestamp for lv in kept}
    assert all(lv.confluences == ["session_time"] for lv in kept)


def test_session_time_is_a_no_op_on_daily_bars(ranging):
    """Every daily "session" is one bar, so applying this would drop everything
    -- it passes the levels through untouched instead."""
    df, _ = ranging
    levels = [_level(df.index[-1], 100.0, "long")]

    kept = filters.session_time(df, levels)

    assert kept == levels
    assert kept[0].confluences == []

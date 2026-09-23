import math

import numpy as np
import pandas as pd

from market_lab.core.indicators import LinearTrendResult
from market_lab.core.liquidity import LiquidityLevel
from market_lab.core.patterns.candlestick_patterns import PatternResult
from market_lab.core.pd_array import DealingRange, OrderBlock
from market_lab.core.divergence import Divergence
from market_lab.core.sfp_liquidity import SFPLiquidityCombo
from market_lab.core.plotly_charts import (
    TradeMarker,
    _line_xy_with_session_breaks,
    build_interactive_chart,
)
from market_lab.core.smc_luxalgo import (
    detect_structure_events as smc_detect_structure_events,
    find_leg_pivots,
    find_order_blocks as smc_find_order_blocks,
)
from market_lab.core.structure import StructureEvent, SwingFailurePattern, SwingPoint
from market_lab.core.trend_matrix import compute_trend_matrix
from market_lab.core.trendlines import SwingTrendline
from market_lab.core.waves import WaveCount, WavePoint
from tests.synth import make_bars


def _daily_bars(n=10):
    idx = pd.date_range("2026-01-05", periods=n, freq="D")  # starts on a Monday
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000},
        index=idx,
    )


def _daily_bars_with_subchart_columns(n=30):
    df = _daily_bars(n)
    df["rsi14"] = 50.0
    df["macd"] = 1.0
    df["macd_signal"] = 0.5
    df["macd_hist"] = 0.5
    df["volume_delta"] = 100.0
    df["cvd"] = 500.0
    return df


def _intraday_bars(session_hours=(10, 11, 12, 13, 14, 15, 16), days=3):
    idx = pd.DatetimeIndex(
        [pd.Timestamp("2026-01-05") + pd.Timedelta(days=d, hours=h) for d in range(days) for h in session_hours]
    )
    n = len(idx)
    return pd.DataFrame(
        {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000},
        index=idx,
    )


def test_daily_chart_only_hides_weekends():
    fig = build_interactive_chart("TEST", _daily_bars())

    breaks = fig.layout.xaxis.rangebreaks
    assert len(breaks) == 1
    assert breaks[0].bounds == ("sat", "mon")


def test_intraday_chart_hides_weekends_and_the_actual_session_gap():
    # A 10:00-16:00 session (ASX hours) -- the break should span exactly
    # 16:00 through 10:00 the next day, read off the data itself.
    fig = build_interactive_chart("TEST", _intraday_bars(session_hours=(10, 11, 12, 13, 14, 15, 16)))

    breaks = fig.layout.xaxis.rangebreaks
    assert len(breaks) == 2
    assert breaks[0].bounds == ("sat", "mon")
    assert breaks[1].pattern == "hour"
    # 17.0, not 16.0: the 16:00 bar covers 16:00-17:00, and a break starting
    # at 16.0 would swallow the session's own last candle.
    assert breaks[1].bounds == (17.0, 10.0)


def test_intraday_chart_adapts_to_different_session_hours():
    # A 9:30-16:00 session (US hours) -- confirms the bounds track whatever
    # hours actually appear in the data, not a hardcoded market's session.
    idx = pd.DatetimeIndex(
        [pd.Timestamp("2026-01-05 09:30") + pd.Timedelta(hours=h) for h in range(0, 7)]
    )
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 1000}, index=idx)

    fig = build_interactive_chart("TEST", df)

    breaks = fig.layout.xaxis.rangebreaks
    assert breaks[1].bounds == (16.5, 9.5)


def test_no_bar_falls_inside_the_hidden_overnight_window():
    """The regression this guards: the break used to start at the last bar's
    own timestamp, so every session's closing candle landed in the hidden
    region and Plotly collapsed it onto the boundary -- candles and volume
    bars visibly overlapping. On a 4h US chart that was half of all bars,
    since the session is only two bars wide.
    """
    df = _intraday_bars(session_hours=(10, 13), days=5)  # two bars a session

    fig = build_interactive_chart("TEST", df)

    hour_break = next(b for b in fig.layout.xaxis.rangebreaks if b.pattern == "hour")
    end, start = hour_break.bounds
    for stamp in df.index:
        hour = stamp.hour + stamp.minute / 60
        hidden = (hour >= end or hour < start) if end > start else (end <= hour < start)
        assert not hidden, f"{stamp} falls in the hidden window {end}-{start}"


def test_dealing_range_draws_premium_discount_and_an_equilibrium_band():
    dr = DealingRange(high=110.0, low=90.0, equilibrium=100.0, high_date="d1", low_date="d2")

    fig = build_interactive_chart("TEST", _daily_bars(), dealing_range=dr)

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    assert len(rects) == 3  # premium, discount, equilibrium band

    # Equilibrium band is centered on 100.0, strictly inside the full range.
    eq_band = next(r for r in rects if r.y0 > 90.0 and r.y1 < 110.0)
    assert eq_band.y0 < 100.0 < eq_band.y1

    premium = next(r for r in rects if r.y1 == 110.0)
    discount = next(r for r in rects if r.y0 == 90.0)
    assert premium.fillcolor == "#e35d6a"
    assert discount.fillcolor == "#4a90d9"


def test_bos_is_solid_and_choch_is_dashed():
    events = [
        StructureEvent(date=pd.Timestamp("2026-01-06"), price=101.0, label="BOS", direction="bullish", level_date=pd.Timestamp("2026-01-05")),
        StructureEvent(date=pd.Timestamp("2026-01-07"), price=99.0, label="ChoCH", direction="bearish", level_date=pd.Timestamp("2026-01-06")),
    ]

    fig = build_interactive_chart("TEST", _daily_bars(), events=events)

    lines = [s for s in fig.layout.shapes if s.type == "line"]
    bos_line = next(ln for ln in lines if ln.y0 == 101.0)
    choch_line = next(ln for ln in lines if ln.y0 == 99.0)

    assert bos_line.line.dash == "solid"
    assert choch_line.line.dash == "dash"
    assert bos_line.line.color != choch_line.line.color


def test_order_block_zone_opacity_varies_by_strength_tier():
    weak_ob = OrderBlock(
        kind="ob", type="bullish", start_date=pd.Timestamp("2026-01-05"), end_date=pd.Timestamp("2026-01-06"),
        event_date=pd.Timestamp("2026-01-05"), bottom=95.0, top=96.0, strength="weak",
    )
    strong_ob = OrderBlock(
        kind="ob", type="bullish", start_date=pd.Timestamp("2026-01-07"), end_date=pd.Timestamp("2026-01-08"),
        event_date=pd.Timestamp("2026-01-07"), bottom=97.0, top=98.0, strength="strong",
    )

    fig = build_interactive_chart("TEST", _daily_bars(), zones={"ob": [weak_ob, strong_ob]})

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    weak_rect = next(r for r in rects if r.y0 == 95.0)
    strong_rect = next(r for r in rects if r.y0 == 97.0)
    assert strong_rect.opacity > weak_rect.opacity


def test_swing_failure_patterns_are_marked_and_confirmed_ones_are_distinguishable():
    sfps = [
        SwingFailurePattern(
            date=pd.Timestamp("2026-01-06"), swept_level=101.0, swept_swing_date=pd.Timestamp("2026-01-05"),
            type="bearish", close_back_ratio=0.4, confirmed=True,
        ),
        SwingFailurePattern(
            date=pd.Timestamp("2026-01-07"), swept_level=99.0, swept_swing_date=pd.Timestamp("2026-01-06"),
            type="bullish", close_back_ratio=0.3, confirmed=False,
        ),
    ]

    fig = build_interactive_chart("TEST", _daily_bars(), swing_failure_patterns=sfps)

    sfp_traces = [t for t in fig.data if t.name and t.name.startswith("SFP")]
    assert len(sfp_traces) == 2
    assert {t.name for t in sfp_traces} == {"SFP (confirmed)", "SFP (unconfirmed)"}


def test_structural_protection_labels_are_distinct_from_swing_strength_labels():
    swings = [SwingPoint(date=pd.Timestamp("2026-01-06"), type="H", price=101.0, label="HH")]

    fig = build_interactive_chart("TEST", _daily_bars(), swings=swings, structural_protection=["weak"])

    texts = [a.text for a in fig.layout.annotations]
    assert any("structure" in t and "Weak" in t for t in texts)


def test_entry_markers_annotate_aggressive_and_conservative_prices():
    ob = OrderBlock(
        kind="ob", type="bullish", start_date=pd.Timestamp("2026-01-05"), event_date=pd.Timestamp("2026-01-05"),
        bottom=95.0, top=96.0,
    )
    entry_markers = [(ob, {"aggressive": 96.0, "conservative": 95.5})]

    fig = build_interactive_chart("TEST", _daily_bars(), entry_markers=entry_markers)

    texts = {(a.text, a.y) for a in fig.layout.annotations}
    assert ("A", 96.0) in texts
    assert ("C", 95.5) in texts


def test_no_subcharts_by_default_gives_the_original_two_row_layout():
    fig = build_interactive_chart("TEST", _daily_bars())

    yaxis_keys = [k for k in fig.layout if k.startswith("yaxis")]
    assert len(yaxis_keys) == 2  # only 2 rows (price, volume) -- no third row exists
    trace_names = {t.name for t in fig.data}
    assert "RSI(14)" not in trace_names
    assert "MACD" not in trace_names


def test_subcharts_adds_one_row_per_requested_panel_in_order():
    df = _daily_bars_with_subchart_columns()

    fig = build_interactive_chart("TEST", df, subcharts=["volume", "rsi", "macd", "volume_delta", "cvd"])

    trace_names = {t.name for t in fig.data}
    assert {"RSI(14)", "MACD", "Signal", "MACD Hist", "Volume Delta", "CVD"} <= trace_names

    # row assignment: price=1, volume=2, rsi=3, macd=4, volume_delta=5, cvd=6
    rsi_trace = next(t for t in fig.data if t.name == "RSI(14)")
    macd_trace = next(t for t in fig.data if t.name == "MACD")
    vd_trace = next(t for t in fig.data if t.name == "Volume Delta")
    cvd_trace = next(t for t in fig.data if t.name == "CVD")
    assert rsi_trace.yaxis == "y3"
    assert macd_trace.yaxis == "y4"
    assert vd_trace.yaxis == "y5"
    assert cvd_trace.yaxis == "y6"


def test_rsi14_column_still_auto_adds_an_rsi_panel_without_explicit_subcharts():
    # Backward compat: screener/ui/app.py sets df["rsi14"] directly and
    # never passes `subcharts` -- this must keep working unchanged.
    df = _daily_bars()
    df["rsi14"] = 55.0

    fig = build_interactive_chart("TEST", df)

    assert any(t.name == "RSI(14)" for t in fig.data)


def test_explicit_rsi_subchart_does_not_duplicate_the_autodetected_panel():
    df = _daily_bars_with_subchart_columns()

    fig = build_interactive_chart("TEST", df, subcharts=["rsi"])

    assert sum(1 for t in fig.data if t.name == "RSI(14)") == 1


def test_session_breaks_are_not_inserted_for_daily_bars():
    df = _daily_bars()
    df["rsi14"] = 50.0

    xs, ys = _line_xy_with_session_breaks(df, "rsi14")

    assert len(xs) == len(df)
    assert not any(isinstance(y, float) and math.isnan(y) for y in ys)


def test_session_breaks_insert_a_nan_between_each_intraday_session():
    df = _intraday_bars(session_hours=(10, 11, 12, 13, 14, 15, 16), days=3)
    df["rsi14"] = 50.0

    xs, ys = _line_xy_with_session_breaks(df, "rsi14")

    nan_positions = [i for i, y in enumerate(ys) if isinstance(y, float) and math.isnan(y)]
    assert len(nan_positions) == 2  # one break between day1/day2, one between day2/day3
    assert len(xs) == len(df) + 2

    # each inserted break's x sits strictly between the two real bars it separates.
    for pos in nan_positions:
        assert xs[pos - 1] < xs[pos] < xs[pos + 1]


def test_rsi_panel_trace_has_no_connecting_line_across_the_overnight_gap():
    df = _intraday_bars(session_hours=(10, 11, 12, 13, 14, 15, 16), days=3)
    df["rsi14"] = 50.0

    fig = build_interactive_chart("TEST", df)

    rsi_trace = next(t for t in fig.data if t.name == "RSI(14)")
    nan_count = sum(1 for y in rsi_trace.y if isinstance(y, float) and math.isnan(y))
    assert nan_count == 2


def test_no_subcharts_arg_defaults_to_volume_only_for_backward_compat():
    # e.g. screener/ui/app.py never passes `subcharts` -- it must keep
    # getting the traditional always-on Volume panel, nothing else.
    fig = build_interactive_chart("TEST", _daily_bars())

    trace_names = {t.name for t in fig.data}
    assert "Volume" in trace_names

    yaxis_keys = [k for k in fig.layout if k.startswith("yaxis")]
    assert len(yaxis_keys) == 2  # price + volume, no more


def test_explicit_empty_subcharts_list_means_no_subcharts_at_all_not_even_volume():
    fig = build_interactive_chart("TEST", _daily_bars(), subcharts=[])

    trace_names = {t.name for t in fig.data}
    assert "Volume" not in trace_names

    yaxis_keys = [k for k in fig.layout if k.startswith("yaxis")]
    assert len(yaxis_keys) == 1  # price only


def test_volume_is_toggleable_and_repositionable_like_any_other_subchart():
    df = _daily_bars_with_subchart_columns()

    # Volume placed *after* RSI here -- and the row it lands on must follow
    # that order, i.e. Volume is no longer hardcoded to row 2.
    fig = build_interactive_chart("TEST", df, subcharts=["rsi", "volume"])

    rsi_trace = next(t for t in fig.data if t.name == "RSI(14)")
    volume_trace = next(t for t in fig.data if t.name == "Volume")
    assert rsi_trace.yaxis == "y2"
    assert volume_trace.yaxis == "y3"


def test_trend_matrix_renders_flip_lines_target_lines_and_a_stop_line_on_the_price_panel():
    closes = (
        [100, 96, 92, 88, 84, 80]
        + [85, 90, 95, 100, 105, 110]
        + [107, 104, 101]
        + [105, 112, 120, 130, 140, 150]
        + [147, 144, 141]
        + [130, 110, 90, 70, 50, 30]
    )
    df = make_bars([(c, c + 1, c - 1, c) for c in closes])
    trend_matrix = compute_trend_matrix(df, ms_len=2, atr_length=3, atr_mult=1.0, target_step_mult=1.0)

    fig = build_interactive_chart("TEST", df, trend_matrix=trend_matrix)

    lines = [s for s in fig.layout.shapes if s.type == "line"]
    choch_lines = [ln for ln in lines if ln.line.width == 2 and ln.line.dash == "solid"]
    assert len(choch_lines) >= 1  # the ChoCh flip line(s)

    dashed = [ln for ln in lines if ln.line.dash == "dash"]
    assert dashed, "expected at least one hit-target dashed line given the size of this rally"

    texts = [a.text for a in fig.layout.annotations]
    assert any(t in ("ChoCh ↑", "ChoCh ↓") for t in texts)

    stop_traces = [t for t in fig.data if t.name == "MS Trailing Stop"]
    assert stop_traces
    # No shaded fill -- Plotly's fill mechanisms (tonexty/toself/path) all
    # render a spurious diagonal instead of hugging price once rangebreaks
    # are applied, so the line is intentionally left unfilled (see
    # `_add_trend_matrix_trailing_stop`'s docstring).
    assert all(t.fill is None for t in stop_traces)
    assert {t.line.color for t in stop_traces} <= {"#34e67e", "#ff52f1"}


def test_trend_matrix_trailing_stop_breaks_across_intraday_session_gaps():
    closes = (
        [100, 96, 92, 88, 84, 80]
        + [85, 90, 95, 100, 105, 110]
        + [107, 104, 101]
        + [105, 112, 120, 130, 140, 150]
        + [147, 144, 141]
        + [130, 110, 90, 70, 50, 30]
    )
    idx = pd.DatetimeIndex(
        [pd.Timestamp("2026-01-05") + pd.Timedelta(days=d, hours=h) for d in range(6) for h in (10, 11, 12, 13, 14)]
    )
    df = pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes], "low": [c - 1 for c in closes], "close": closes, "volume": 1000},
        index=idx,
    )
    trend_matrix = compute_trend_matrix(df, ms_len=2, atr_length=3)
    assert trend_matrix.flips, "fixture must produce at least one real flip to exercise real (non-NaN) stop values"

    fig = build_interactive_chart("TEST", df, trend_matrix=trend_matrix)

    stop_traces = [t for t in fig.data if t.name == "MS Trailing Stop"]
    assert stop_traces
    raw_nan_count = int(trend_matrix.trailing_stop.isna().sum())
    rendered_nan_count = sum(1 for t in stop_traces for y in t.y if isinstance(y, float) and math.isnan(y))
    # session breaks add NaNs beyond whatever the simulation itself produced (flip bars, pre-flip warmup)
    assert rendered_nan_count > raw_nan_count


def test_smc_luxalgo_structure_and_order_blocks_render_on_the_price_panel():
    closes = (
        [100, 96, 92, 88, 84, 80]
        + [85, 90, 95, 100, 105, 110]
        + [107, 104, 101]
        + [105, 112, 120, 130, 140, 150]
        + [147, 144, 141]
        + [130, 110, 90, 70, 50, 30]
    )
    df = make_bars([(c, c + 1, c - 1, c) for c in closes])
    pivots = find_leg_pivots(df, size=2)
    events = smc_detect_structure_events(df, pivots)
    blocks = smc_find_order_blocks(df, events)
    assert events and blocks, "fixture must produce at least one event and one order block to exercise rendering"

    fig = build_interactive_chart(
        "TEST", df,
        smc_swing_structure=events,
        smc_swing_order_blocks=blocks,
    )

    texts = [a.text for a in fig.layout.annotations]
    assert any(t in ("BOS", "CHoCH") for t in texts)
    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    assert len(rects) == len(blocks)


def test_rolling_overlays_stay_continuous_across_intraday_session_gaps():
    # Regression guard: SMA/EMA/Bollinger roll straight through the overnight
    # gap, so their value at a session's first bar follows from the previous
    # session's bars. Breaking the line there carved one continuous indicator
    # into one fragment per trading day -- the "broken lines on low TFs" bug.
    df = _intraday_bars(days=3)
    df["sma10"] = 100.0
    df["ema10"] = 100.0
    df["bb_mid"] = 100.0

    fig = build_interactive_chart("TEST", df)

    for name in ("sma10", "ema10", "bb_mid"):
        trace = next(t for t in fig.data if t.name == name)
        nans = [y for y in trace.y if isinstance(y, float) and math.isnan(y)]
        assert not nans, f"{name} was broken into per-session fragments"
        assert len(trace.y) == len(df)


def test_vwap_still_breaks_across_intraday_session_gaps():
    # The other half of the distinction: VWAP's accumulation genuinely
    # restarts each session on intraday bars, so a connector there would
    # join unrelated values.
    df = _intraday_bars(days=3)
    df["vwap"] = 100.0

    fig = build_interactive_chart("TEST", df)

    trace = next(t for t in fig.data if t.name == "vwap")
    nans = [y for y in trace.y if isinstance(y, float) and math.isnan(y)]
    assert len(nans) == 2  # one per boundary between the 3 sessions


def test_rolling_overlays_are_unaffected_on_daily_bars():
    # Daily bars have no intraday session boundary either way -- this just
    # pins that the two paths agree there.
    df = _daily_bars(30)
    df["sma10"] = 100.0
    df["vwap"] = 100.0

    fig = build_interactive_chart("TEST", df)

    for name in ("sma10", "vwap"):
        trace = next(t for t in fig.data if t.name == name)
        assert len(trace.y) == len(df)
        assert not [y for y in trace.y if isinstance(y, float) and math.isnan(y)]


def test_sma_ema_columns_present_on_df_render_as_price_overlay_traces():
    df = _daily_bars(30)
    df["sma10"] = 100.0
    df["ema30"] = 101.0

    fig = build_interactive_chart("TEST", df)

    trace_names = {t.name for t in fig.data}
    assert {"sma10", "ema30"} <= trace_names
    assert "sma30" not in trace_names  # not present as a df column -- not drawn


def test_vwap_and_bollinger_band_edges_render_dashed_while_the_midline_stays_solid():
    df = _daily_bars(30)
    df["vwap"] = 100.0
    df["vwap_upper"] = 101.0
    df["vwap_lower"] = 99.0
    df["bb_mid"] = 100.0
    df["bb_upper"] = 102.0
    df["bb_lower"] = 98.0

    fig = build_interactive_chart("TEST", df)

    overlay_names = {"vwap", "vwap_upper", "vwap_lower", "bb_mid", "bb_upper", "bb_lower"}
    by_name = {t.name: t for t in fig.data if t.name in overlay_names}
    assert by_name["vwap"].line.dash == "solid"
    assert by_name["vwap_upper"].line.dash == "dot"
    assert by_name["vwap_lower"].line.dash == "dot"
    assert by_name["bb_mid"].line.dash == "solid"
    assert by_name["bb_upper"].line.dash == "dot"
    assert by_name["bb_lower"].line.dash == "dot"
    # Deliberately no shaded fill -- same rangebreaks+fill diagonal bug
    # this app avoids for the Trend Matrix trailing stop.
    assert all(t.fill is None for t in by_name.values())


def test_trend_projection_renders_a_solid_fit_and_a_dashed_forecast():
    df = _daily_bars(30)
    trend_projection = LinearTrendResult(
        fit_dates=list(df.index[-10:]),
        fit_values=[100.0 + i for i in range(10)],
        projection_dates=list(pd.bdate_range(start=df.index[-1] + pd.Timedelta(days=1), periods=5)),
        projection_values=[110.0 + i for i in range(5)],
    )

    fig = build_interactive_chart("TEST", df, trend_projection=trend_projection)

    fit_trace = next(t for t in fig.data if t.name == "Trend projection (fit)")
    forecast_trace = next(t for t in fig.data if t.name == "Trend projection (forecast)")
    assert fit_trace.line.dash in (None, "solid")
    assert forecast_trace.line.dash == "dash"
    assert fit_trace.line.color == forecast_trace.line.color


def test_swing_trendlines_render_one_line_per_kind_colored_by_kind():
    df = _daily_bars(30)
    swing_trendlines = [
        SwingTrendline(start_date=df.index[2], start_price=90.0, end_date=df.index[-1], end_price=100.0, kind="support"),
        SwingTrendline(start_date=df.index[3], start_price=110.0, end_date=df.index[-1], end_price=95.0, kind="resistance"),
    ]

    fig = build_interactive_chart("TEST", df, swing_trendlines=swing_trendlines)

    support_trace = next(t for t in fig.data if t.name == "Support trendline")
    resistance_trace = next(t for t in fig.data if t.name == "Resistance trendline")
    assert support_trace.line.color == "#1a9850"
    assert resistance_trace.line.color == "#d73027"
    assert list(support_trace.x) == [df.index[2], df.index[-1]]
    assert list(support_trace.y) == [90.0, 100.0]


def _pattern(name, signal, strength, start, end, date):
    return PatternResult(
        date=date, pattern_name=name, signal_type=signal, strength=strength,
        description="", candle_indices=list(range(start, end + 1)),
    )


def test_candlestick_pattern_boxes_are_green_bullish_and_red_bearish():
    df = _daily_bars(30)
    patterns = [
        _pattern("Morning Star", "bullish", "strong", 5, 7, df.index[7]),
        _pattern("Evening Star", "bearish", "strong", 12, 14, df.index[14]),
    ]

    fig = build_interactive_chart("TEST", df, candlestick_patterns=patterns)

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    assert len(rects) == 2
    assert {r.fillcolor for r in rects} == {"#1a9850", "#d73027"}
    # Behind the candles, the convention every zone renderer here follows.
    assert all(r.layer == "below" for r in rects)


def test_candlestick_pattern_box_spans_its_own_candles_wick_to_wick():
    df = _daily_bars(30)
    df.iloc[6, df.columns.get_loc("high")] = 120.0
    df.iloc[7, df.columns.get_loc("low")] = 80.0

    fig = build_interactive_chart(
        "TEST", df, candlestick_patterns=[_pattern("Morning Star", "bullish", "strong", 5, 7, df.index[7])],
    )

    rect = next(s for s in fig.layout.shapes if s.type == "rect")
    assert rect.y1 == 120.0  # highest high across the span
    assert rect.y0 == 80.0   # lowest low across the span
    # Padded by half a bar so the box encloses its outer candles.
    assert pd.Timestamp(rect.x0) < df.index[5]
    assert pd.Timestamp(rect.x1) > df.index[7]


def test_candlestick_pattern_opacity_tracks_detector_strength():
    df = _daily_bars(30)
    patterns = [
        _pattern("Bullish Engulfing", "bullish", "strong", 4, 5, df.index[5]),
        _pattern("Hammer", "bullish", "weak", 10, 10, df.index[10]),
    ]

    fig = build_interactive_chart("TEST", df, candlestick_patterns=patterns)

    rects = sorted((s for s in fig.layout.shapes if s.type == "rect"), key=lambda r: r.opacity)
    assert rects[0].opacity < rects[-1].opacity


def test_only_the_most_recent_candlestick_patterns_are_labelled():
    # Every hit keeps a box; text is capped so a common pattern can't turn
    # the price panel into an unreadable stripe of overlapping labels.
    df = _daily_bars(60)
    patterns = [_pattern("Hammer", "bullish", "moderate", i, i, df.index[i]) for i in range(40)]

    fig = build_interactive_chart("TEST", df, candlestick_patterns=patterns)

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    labels = [a for a in fig.layout.annotations if a.text == "Hammer"]
    assert len(rects) == 40
    assert len(labels) == 10
    # The ones kept are the latest, which is where a reader looks first.
    assert min(pd.Timestamp(a.x) for a in labels) >= df.index[30]


def test_candlestick_patterns_get_a_hover_trace_per_direction():
    # Shapes carry no hover and no legend entry, so every hit -- labelled or
    # not -- is named by a marker trace instead.
    df = _daily_bars(30)
    patterns = [
        _pattern("Morning Star", "bullish", "strong", 5, 7, df.index[7]),
        _pattern("Evening Star", "bearish", "strong", 12, 14, df.index[14]),
    ]

    fig = build_interactive_chart("TEST", df, candlestick_patterns=patterns)

    names = {t.name for t in fig.data}
    assert {"Bullish pattern", "Bearish pattern"} <= names
    bullish = next(t for t in fig.data if t.name == "Bullish pattern")
    assert list(bullish.text) == ["Morning Star"]


def test_neutral_patterns_are_not_drawn():
    # Doji/Spinning Top have no bullish-or-bearish reading, so they get no
    # box rather than an arbitrary colour.
    df = _daily_bars(30)
    fig = build_interactive_chart(
        "TEST", df, candlestick_patterns=[_pattern("Doji", "neutral", "weak", 5, 5, df.index[5])],
    )

    assert not [s for s in fig.layout.shapes if s.type == "rect"]


def _trade(date, side, shares, price):
    return TradeMarker(date=date, side=side, shares=shares, price=price)


def test_trades_render_as_buy_and_sell_markers_at_the_fill_price():
    df = _daily_bars(10)
    trades = [
        _trade(df.index[2], "BUY", 400, 99.25),
        _trade(df.index[6], "SELL", 150, 100.75),
    ]

    fig = build_interactive_chart("TEST", df, trades=trades)

    buys = next(t for t in fig.data if (t.name or "").startswith("Buy"))
    sells = next(t for t in fig.data if (t.name or "").startswith("Sell"))
    assert buys.marker.symbol == "triangle-up"
    assert sells.marker.symbol == "triangle-down"
    assert buys.marker.color == "#1a9850"
    assert sells.marker.color == "#d73027"
    # Positioned at the fill, not the candle's close (100.5 here), so a bad
    # fill inside the bar's range is visible as exactly that.
    assert list(buys.y) == [99.25]
    assert list(sells.y) == [100.75]
    assert list(buys.text) == ["400"]
    assert list(sells.text) == ["150"]


def test_trade_markers_snap_onto_real_bars_of_an_intraday_chart():
    """Regression: a ledger's trade_date is a plain date while an intraday
    index is timestamps, so an unsnapped marker lands at midnight -- inside
    the overnight gap `_apply_rangebreaks` compresses away, hiding it.
    """
    df = _intraday_bars(days=3)
    trade_day = pd.Timestamp(df.index[8]).normalize()  # midnight, not a bar

    fig = build_interactive_chart("TEST", df, trades=[_trade(trade_day, "BUY", 100, 100.0)])

    buys = next(t for t in fig.data if (t.name or "").startswith("Buy"))
    assert list(buys.x)[0] in set(df.index)


def test_trade_markers_handle_a_timezone_aware_chart_index():
    """Regression: OHLCV bars carry the exchange's timezone while trade dates
    are naive, and pandas refuses to compare the two -- which silently cost
    the markers on every real (tz-aware) chart.
    """
    df = _daily_bars(10)
    df.index = df.index.tz_localize("Australia/Sydney")

    fig = build_interactive_chart("TEST", df, trades=[_trade(pd.Timestamp("2026-01-07"), "BUY", 10, 100.0)])

    buys = next(t for t in fig.data if (t.name or "").startswith("Buy"))
    assert len(buys.x) == 1
    assert list(buys.x)[0] in set(df.index)


def test_trade_marker_counts_appear_in_the_legend_name():
    df = _daily_bars(10)
    trades = [_trade(df.index[i], "BUY", 10, 100.0) for i in range(3)]

    fig = build_interactive_chart("TEST", df, trades=trades)

    assert next(t for t in fig.data if (t.name or "").startswith("Buy")).name == "Buy (3)"


def test_no_trade_traces_without_trades():
    fig = build_interactive_chart("TEST", _daily_bars(10))
    assert not [t for t in fig.data if (t.name or "").startswith(("Buy", "Sell"))]


def test_cvd_is_a_line_not_a_bar_histogram():
    """CVD is a running total: its meaning is in the slope and in divergence
    from price. Drawn as bars from zero (as it was) every bar just restates
    the same accumulated figure, reading as a solid block off one edge.
    """
    df = _daily_bars_with_subchart_columns()
    df["cvd"] = [1000.0 * i for i in range(len(df))]

    fig = build_interactive_chart("TEST", df, subcharts=["cvd"])

    cvd = next(t for t in fig.data if t.name == "CVD")
    assert cvd.type == "scatter"
    assert cvd.mode == "lines"


def test_cvd_is_single_colored_rather_than_signed_green_red():
    # A cumulative total's sign only reflects where the loaded window starts,
    # so coloring by it implies a reading that isn't there.
    df = _daily_bars_with_subchart_columns()
    df["cvd"] = [-5000.0, -2000.0, 1000.0] + [500.0] * (len(df) - 3)

    fig = build_interactive_chart("TEST", df, subcharts=["cvd"])

    cvd = next(t for t in fig.data if t.name == "CVD")
    assert isinstance(cvd.line.color, str)  # one color, not a per-point list


def _level(price, side, start, end, *, swept=False, kind=None, pool=1):
    return LiquidityLevel(
        price=price, side=side, start_date=start, end_date=end,
        swept=swept, swept_date=end if swept else None, swept_kind=kind, pool_size=pool,
    )


def test_resting_liquidity_runs_to_the_right_edge_and_swept_stops_at_its_sweep():
    df = _daily_bars(10)
    levels = [
        _level(110.0, "buyside", df.index[2], df.index[-1]),
        _level(90.0, "sellside", df.index[1], df.index[5], swept=True, kind="wick"),
    ]

    fig = build_interactive_chart("TEST", df, liquidity_levels=levels)

    lines = [s for s in fig.layout.shapes if s.type == "line"]
    resting = next(ln for ln in lines if ln.y0 == 110.0)
    swept = next(ln for ln in lines if ln.y0 == 90.0)
    assert pd.Timestamp(resting.x1) == df.index[-1]   # orders still sitting there
    assert pd.Timestamp(swept.x1) == df.index[5]      # stops at the bar that took it
    assert resting.opacity > swept.opacity


def test_buyside_is_red_and_sellside_green():
    # Names read backwards against the colours: buyside sits ABOVE price and
    # is where a rally runs out, so it takes the bearish red, matching the
    # EQH/EQL pairing every other level overlay here uses.
    df = _daily_bars(10)
    levels = [
        _level(110.0, "buyside", df.index[2], df.index[-1]),
        _level(90.0, "sellside", df.index[2], df.index[-1]),
    ]

    fig = build_interactive_chart("TEST", df, liquidity_levels=levels)

    lines = {s.y0: s for s in fig.layout.shapes if s.type == "line"}
    assert lines[110.0].line.color == "#F23645"
    assert lines[90.0].line.color == "#089981"


def test_a_close_through_fades_further_than_a_wick_sweep():
    df = _daily_bars(10)
    levels = [
        _level(110.0, "buyside", df.index[1], df.index[4], swept=True, kind="wick"),
        _level(120.0, "buyside", df.index[1], df.index[4], swept=True, kind="close"),
    ]

    fig = build_interactive_chart("TEST", df, liquidity_levels=levels)

    lines = {s.y0: s for s in fig.layout.shapes if s.type == "line"}
    assert lines[120.0].opacity < lines[110.0].opacity


def test_only_resting_levels_are_labelled_and_pools_show_their_size():
    df = _daily_bars(10)
    levels = [
        _level(110.0, "buyside", df.index[2], df.index[-1], pool=3),
        _level(105.0, "buyside", df.index[2], df.index[-1]),
        _level(90.0, "sellside", df.index[1], df.index[5], swept=True, kind="wick"),
    ]

    fig = build_interactive_chart("TEST", df, liquidity_levels=levels)

    texts = [a.text for a in fig.layout.annotations]
    assert "BSL x3" in texts
    assert "BSL" in texts
    assert not any("SSL" in t for t in texts)  # swept levels stay unlabelled


def test_pool_size_thickens_the_line_but_is_bounded():
    df = _daily_bars(10)
    levels = [
        _level(110.0, "buyside", df.index[2], df.index[-1], pool=1),
        _level(120.0, "buyside", df.index[2], df.index[-1], pool=3),
        _level(130.0, "buyside", df.index[2], df.index[-1], pool=50),
    ]

    fig = build_interactive_chart("TEST", df, liquidity_levels=levels)

    lines = {s.y0: s for s in fig.layout.shapes if s.type == "line"}
    assert lines[120.0].line.width > lines[110.0].line.width
    assert lines[130.0].line.width <= 3.0  # a huge pool can't draw a slab


def _wave(prices, *, direction="bullish", kind="impulse", score=0.82, extended=None):
    df = _daily_bars(12)
    return WaveCount(
        points=[
            WavePoint(label=str(i), date=df.index[i * 2], price=p)
            for i, p in enumerate(prices)
        ],
        direction=direction, kind=kind, extended_wave=extended, ratios={}, score=score,
    )


def test_a_wave_count_draws_a_labelled_polyline_through_its_six_pivots():
    """The one overlay in this file that needs lines and labels together:
    the zig-zag shape is most of the information, and it is meaningless
    without knowing which vertex is wave 3.
    """
    df = _daily_bars(12)
    count = _wave([100.0, 200.0, 138.2, 300.0, 238.2, 338.2])

    fig = build_interactive_chart("TEST", df, wave_count=count)

    trace = next(t for t in fig.data if (t.name or "").startswith("Wave count"))
    assert trace.mode == "lines+markers+text"
    assert list(trace.text) == ["0", "1", "2", "3", "4", "5"]
    assert list(trace.y) == [100.0, 200.0, 138.2, 300.0, 238.2, 338.2]


def test_wave_labels_sit_above_highs_and_below_lows():
    # Same per-point textposition device `_add_swings` uses, which also keeps
    # these clear of that overlay's own HH/HL text when both are enabled.
    count = _wave([100.0, 200.0, 138.2, 300.0, 238.2, 338.2])

    fig = build_interactive_chart("TEST", _daily_bars(12), wave_count=count)

    trace = next(t for t in fig.data if (t.name or "").startswith("Wave count"))
    assert list(trace.textposition) == [
        "bottom center", "top center", "bottom center",
        "top center", "bottom center", "top center",
    ]


def test_the_fit_score_appears_in_the_legend():
    # Counts are ambiguous, so the score has to be visible rather than
    # implied by the drawing.
    count = _wave([100.0, 200.0, 138.2, 300.0, 238.2, 338.2], score=0.47)

    fig = build_interactive_chart("TEST", _daily_bars(12), wave_count=count)

    assert any((t.name or "") == "Wave count (0.47)" for t in fig.data)


def test_a_diagonal_draws_dashed_and_says_so():
    count = _wave([100.0, 200.0, 150.0, 230.0, 195.0, 235.0], kind="diagonal")

    fig = build_interactive_chart("TEST", _daily_bars(12), wave_count=count)

    trace = next(t for t in fig.data if (t.name or "").startswith("Wave diagonal"))
    assert trace.line.dash == "dot"


def test_a_truncated_count_draws_dashdot_and_names_the_shortfall():
    """Lesson 12. The shortfall is the whole content of a truncation, so it
    belongs in the legend rather than only in the ratios -- and the dash
    keeps it from passing for a clean impulse the way a diagonal can't.
    """
    count = _wave([100.0, 200.0, 150.0, 300.0, 250.0, 290.0], kind="truncated")
    count.ratios["w5_shortfall"] = 0.0667

    fig = build_interactive_chart("TEST", _daily_bars(12), wave_count=count)

    trace = next(t for t in fig.data if (t.name or "").startswith("Wave truncated"))
    assert trace.line.dash == "dashdot"
    assert "missed by 7%" in trace.name


def test_an_extended_wave_is_named_in_the_legend():
    count = _wave([100.0, 200.0, 150.0, 550.0, 450.0, 600.0], extended="3")

    fig = build_interactive_chart("TEST", _daily_bars(12), wave_count=count)

    assert any("W3 extended" in (t.name or "") for t in fig.data)


def test_bullish_and_bearish_counts_take_the_direction_colours():
    df = _daily_bars(12)
    bull = build_interactive_chart("TEST", df, wave_count=_wave([100.0, 200.0, 138.2, 300.0, 238.2, 338.2]))
    bear = build_interactive_chart(
        "TEST", df,
        wave_count=_wave([300.0, 200.0, 261.8, 100.0, 161.8, 61.8], direction="bearish"),
    )

    assert next(t for t in bull.data if (t.name or "").startswith("Wave")).line.color == "#1a9850"
    assert next(t for t in bear.data if (t.name or "").startswith("Wave")).line.color == "#d73027"


def test_no_wave_trace_without_a_count():
    fig = build_interactive_chart("TEST", _daily_bars(12))
    assert not [t for t in fig.data if (t.name or "").startswith("Wave")]


# ------------------------------------------------- S/R map (lesson 14)

def _sr(price, *, timeframe="1d", role="support", score=0.8, first=None,
        flipped=False, absorbed=0, tests=2):
    from market_lab.core.sr_map import SRLevel, SRTest

    visit = SRTest(
        start_date=first, end_date=first, bars=1, kind="test", side="above",
        reaction_atr=1.5, decisive=True, volume_ratio=1.5,
    )
    return SRLevel(
        price=price, low=price - 0.5, high=price + 0.5,
        timeframe=timeframe, role=role, flipped=flipped, flip_date=first if flipped else None,
        swing_count=2, round_number=False, first_date=first, last_test_date=first,
        tests=[visit] * tests, score=score, components={}, absorbed=absorbed,
    )


def test_sr_map_draws_a_zone_and_an_anchor_line_per_level():
    df = _daily_bars(10)
    levels = [_sr(100.0, first=df.index[2]), _sr(105.0, first=df.index[3])]
    fig = build_interactive_chart("X", df, sr_levels=levels)

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    lines = [s for s in fig.layout.shapes if s.type == "line" and s.y0 in (100.0, 105.0)]
    assert len(rects) == 2
    assert len(lines) == 2


def test_an_sr_zone_starts_at_its_own_origin_clamped_to_the_visible_window():
    """A Daily level's first swing routinely predates a 15-min chart's left
    edge; an unclamped x0 silently stretches the figure's x-range."""
    df = _daily_bars(10)
    before = df.index[0] - pd.Timedelta(days=400)
    fig = build_interactive_chart("X", df, sr_levels=[_sr(100.0, first=before)])

    rect = next(s for s in fig.layout.shapes if s.type == "rect")
    assert pd.Timestamp(rect.x0) == df.index[0], "must clamp to the first visible bar"


def test_a_higher_scoring_sr_level_draws_a_thicker_line_bounded_at_three():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=[
        _sr(100.0, score=0.1, first=df.index[1]),
        _sr(105.0, score=1.0, first=df.index[1]),
    ])
    by_price = {s.y0: s for s in fig.layout.shapes if s.type == "line" and s.y0 in (100.0, 105.0)}
    assert by_price[105.0].line.width > by_price[100.0].line.width
    assert by_price[105.0].line.width <= 3.0


def test_the_sr_timeframe_is_encoded_as_the_line_dash():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=[
        _sr(100.0, timeframe="1d", first=df.index[1]),
        _sr(105.0, timeframe="4h", first=df.index[1]),
    ])
    by_price = {s.y0: s for s in fig.layout.shapes if s.type == "line" and s.y0 in (100.0, 105.0)}
    assert by_price[100.0].line.dash == "solid"
    assert by_price[105.0].line.dash == "dash"


def test_a_flipped_sr_level_is_marked_in_its_label():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=[_sr(100.0, flipped=True, first=df.index[1])])
    texts = [a.text for a in fig.layout.annotations]
    assert any("⇄" in t for t in texts)


def test_the_sr_label_carries_timeframe_role_and_test_count():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=[
        _sr(100.0, timeframe="1d", role="support", tests=3, first=df.index[1]),
    ])
    assert any("D S x3" in a.text for a in fig.layout.annotations)


def test_the_sr_legend_entry_names_the_tier_breakdown():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=[
        _sr(100.0, timeframe="1d", first=df.index[1]),
        _sr(105.0, timeframe="4h", first=df.index[1]),
    ])
    names = [t.name for t in fig.data if t.name]
    summary = next(n for n in names if n.startswith("S/R Map"))
    # "1x1d / 1x4h", never "14H" -- the count and the tag must stay legible
    # as separate numbers.
    assert "1\u00d7D" in summary and "1\u00d74H" in summary


def test_no_sr_shapes_without_levels():
    df = _daily_bars(10)
    fig = build_interactive_chart("X", df, sr_levels=None)
    assert not [s for s in fig.layout.shapes if s.type == "rect"]


# ---------------------------------------------------------------------------
# SFP at liquidity -- BigBeluga Market Concepts lesson 13
# ---------------------------------------------------------------------------


def _combo(**kw):
    df = _daily_bars(12)
    base = dict(
        date=df.index[6], level=110.0, side="buyside", direction="short", pool_size=1,
        wick_extreme=115.0, close_back_ratio=0.8, confirmed=True,
        conviction="pair", confluence_kind=None,
    )
    return SFPLiquidityCombo(**{**base, **kw})


def test_a_combo_is_marked_at_the_swept_level():
    fig = build_interactive_chart("TEST", _daily_bars(12), sfp_liquidity_combos=[_combo()])

    trace = next(t for t in fig.data if (t.name or "").startswith("SFP+Liquidity"))
    assert list(trace.y) == [110.0]
    assert trace.marker.symbol == ("triangle-down",)


def test_an_unconfirmed_combo_draws_hollow():
    """The same filled/hollow device `_add_swing_failure_patterns` uses --
    the two overlays are read together, so confirmation has to look the same
    in both.
    """
    fig = build_interactive_chart(
        "TEST", _daily_bars(12), sfp_liquidity_combos=[_combo(confirmed=False)]
    )

    trace = next(t for t in fig.data if (t.name or "").startswith("SFP+Liquidity"))
    assert "unconfirmed" in trace.name
    assert trace.marker.color == "rgba(0,0,0,0)"


def test_the_conviction_tier_is_named_and_sized():
    fig = build_interactive_chart(
        "TEST", _daily_bars(12),
        sfp_liquidity_combos=[_combo(conviction="triple", confluence_kind="order_block")],
    )

    trace = next(t for t in fig.data if (t.name or "").startswith("SFP+Liquidity"))
    assert "triple" in trace.name
    assert trace.marker.size > 11


def test_confirmed_and_unconfirmed_combos_split_into_their_own_traces():
    fig = build_interactive_chart(
        "TEST", _daily_bars(12),
        sfp_liquidity_combos=[_combo(), _combo(confirmed=False)],
    )

    names = [t.name for t in fig.data if (t.name or "").startswith("SFP+Liquidity")]
    assert len(names) == 2


def test_no_combo_trace_without_combos():
    fig = build_interactive_chart("TEST", _daily_bars(12))

    assert not [t for t in fig.data if (t.name or "").startswith("SFP+Liquidity")]


# ---------------------------------------------------------------------------
# Divergence
# ---------------------------------------------------------------------------


def _divergence(**kw):
    df = _daily_bars(30)
    base = dict(
        oscillator="rsi", kind="regular", direction="bearish", reading="reversal",
        prior_date=df.index[5], prior_price=100.0, prior_value=80.0,
        recent_date=df.index[20], recent_price=110.0, recent_value=70.0,
        bars_apart=15, price_change_pct=10.0, osc_change=-10.0, bars_since=9,
    )
    return Divergence(**{**base, **kw})


def test_a_divergence_draws_on_price_and_on_its_panel():
    """Two traces, not one line: Plotly confines a row's shapes to that row,
    so the price leg and the oscillator leg are separate strokes that the eye
    pairs by their shared x-coordinates.
    """
    df = _daily_bars(30)
    df["rsi14"] = 50.0

    fig = build_interactive_chart(
        "TEST", df, divergences={"rsi": [_divergence()]}, subcharts=["rsi"],
    )

    legs = [t for t in fig.data if (t.name or "").startswith("RSI regular")]
    assert len(legs) == 2
    assert legs[0].yaxis != legs[1].yaxis
    assert list(legs[0].x) == list(legs[1].x)


def test_without_the_panel_only_the_price_leg_draws():
    """Enabling the overlay without the oscillator's own panel is a normal
    state, and the price leg alone is still worth drawing.
    """
    fig = build_interactive_chart(
        "TEST", _daily_bars(30), divergences={"rsi": [_divergence()]},
    )

    assert len([t for t in fig.data if (t.name or "").startswith("RSI regular")]) == 1


def test_regular_draws_solid_and_hidden_dashed():
    """They argue opposite things, so telling them apart must not require
    checking a legend.
    """
    regular = build_interactive_chart(
        "TEST", _daily_bars(30), divergences={"rsi": [_divergence(kind="regular")]},
    )
    hidden = build_interactive_chart(
        "TEST", _daily_bars(30), divergences={"rsi": [_divergence(kind="hidden")]},
    )

    assert next(t for t in regular.data if "regular" in (t.name or "")).line.dash == "solid"
    assert next(t for t in hidden.data if "hidden" in (t.name or "")).line.dash == "dash"


def test_no_divergence_trace_without_divergences():
    fig = build_interactive_chart("TEST", _daily_bars(30))

    assert not [t for t in fig.data if "regular" in (t.name or "") or "hidden" in (t.name or "")]


# ---------------------------------------------------------------------------
# Volume nodes and key level stacks (lessons 15 and 16)
# ---------------------------------------------------------------------------


class _Node:
    def __init__(self, kind, low, high, peak_frac=0.8, is_poc=False):
        self.kind, self.low, self.high = kind, low, high
        self.peak_frac, self.is_poc = peak_frac, is_poc


class _Cluster:
    def __init__(self, price, low, high, sources, independence, strength=0.7,
                 side=None, known_from=None):
        self.price, self.low, self.high = price, low, high
        self.sources, self.independence = sources, independence
        self.strength, self.side, self.known_from = strength, side, known_from


def test_volume_nodes_draw_as_bands():
    df = _daily_bars(40)
    lo = float(df["low"].min())

    fig = build_interactive_chart(
        "TEST", df, volume_nodes=[_Node("hvn", lo, lo + 2), _Node("lvn", lo + 2, lo + 4)],
    )

    assert len(fig.layout.shapes) >= 2
    labels = [a.text for a in fig.layout.annotations]
    assert any(t.startswith("HVN") for t in labels)
    assert any(t.startswith("LVN") for t in labels)


def test_an_lvn_is_drawn_fainter_than_an_hvn():
    """They say opposite things about what price does there, so telling them
    apart must not require reading a legend.
    """
    df = _daily_bars(40)
    lo = float(df["low"].min())

    fig = build_interactive_chart(
        "TEST", df, volume_nodes=[_Node("hvn", lo, lo + 2, peak_frac=1.0), _Node("lvn", lo + 2, lo + 4)],
    )

    hvn, lvn = fig.layout.shapes[0], fig.layout.shapes[1]
    assert hvn.opacity > lvn.opacity


def test_a_stack_label_counts_families_not_levels():
    """The count is the whole claim the lesson makes, so it goes in the label
    rather than a hover.
    """
    df = _daily_bars(40)
    price = float(df["close"].iloc[-1])

    fig = build_interactive_chart(
        "TEST", df,
        key_level_clusters=[_Cluster(price, price - 0.5, price + 0.5, ("pdh", "ob", "poc"), 3)],
    )

    assert any("(3)" in (a.text or "") for a in fig.layout.annotations)


def test_no_node_or_stack_shapes_without_them():
    fig = build_interactive_chart("TEST", _daily_bars(40))

    labels = [a.text or "" for a in fig.layout.annotations]
    assert not any(t.startswith(("HVN", "LVN")) for t in labels)


class _WaveEntry:
    def __init__(self, kind, direction, zone_low, zone_high, invalidation,
                 knowable_at, status="reached"):
        self.kind, self.direction = kind, direction
        self.zone_low, self.zone_high = zone_low, zone_high
        self.invalidation, self.knowable_at, self.status = invalidation, knowable_at, status


def test_a_wave_entry_draws_its_zone_and_its_invalidation():
    """The invalidation is "the only objective part of the idea", so it is
    drawn as well as the zone -- never instead of it.
    """
    df = _daily_bars(40)
    price = float(df["close"].iloc[-1])

    fig = build_interactive_chart(
        "TEST", df,
        wave_entries=[_WaveEntry("wave_two", "long", price - 1, price, price - 3, df.index[10])],
    )

    kinds = [s.type for s in fig.layout.shapes]
    assert "rect" in kinds and "line" in kinds


def test_a_confirmed_wave_entry_is_marked_apart_from_a_reached_one():
    """Reaching the zone is not the trade -- 49.6% against 63.0% measured."""
    df = _daily_bars(40)
    price = float(df["close"].iloc[-1])

    def _label(status):
        fig = build_interactive_chart(
            "TEST", df,
            wave_entries=[_WaveEntry("wave_two", "long", price - 1, price, price - 3,
                                     df.index[10], status=status)],
        )
        return [a.text for a in fig.layout.annotations if a.text and a.text.startswith("W2")][0]

    assert _label("confirmed") != _label("reached")
    assert "✓" in _label("confirmed")


def test_a_zone_is_never_drawn_before_it_was_computable():
    df = _daily_bars(40)
    price = float(df["close"].iloc[-1])
    known = df.index[20]

    fig = build_interactive_chart(
        "TEST", df,
        wave_entries=[_WaveEntry("wave_two", "long", price - 1, price, price - 3, known)],
    )

    assert all(s.x0 == known for s in fig.layout.shapes)


class _OR:
    def __init__(self, date, low, high, formed_at):
        self.date, self.low, self.high, self.formed_at = date, low, high, formed_at
        self.width_atr = 1.5


class _ORBreak:
    def __init__(self, date, direction, level, stop, break_at, decisive=True, failed=False):
        self.date, self.direction, self.level, self.stop = date, direction, level, stop
        self.break_at, self.decisive, self.failed = break_at, decisive, failed


def test_an_opening_range_draws_its_band_and_its_break():
    df = _daily_bars(40)
    lo, hi = float(df["low"].iloc[5]), float(df["high"].iloc[5])
    opening = _OR(df.index[5].date(), lo, hi, df.index[5])

    fig = build_interactive_chart(
        "TEST", df, opening_ranges=[opening],
        opening_range_breaks=[_ORBreak(opening.date, "long", hi, lo, df.index[9])],
    )

    assert any(s.type == "rect" for s in fig.layout.shapes)
    assert any("ORB" in (a.text or "") for a in fig.layout.annotations)


def test_a_drifting_break_is_marked_apart_from_a_decisive_one():
    """"A slow, drifting break is often a fake-out" -- so the two must be
    distinguishable without reading a legend.
    """
    df = _daily_bars(40)
    lo, hi = float(df["low"].iloc[5]), float(df["high"].iloc[5])
    opening = _OR(df.index[5].date(), lo, hi, df.index[5])

    def _label(decisive):
        fig = build_interactive_chart(
            "TEST", df, opening_ranges=[opening],
            opening_range_breaks=[
                _ORBreak(opening.date, "long", hi, lo, df.index[9], decisive=decisive)
            ],
        )
        return [a.text for a in fig.layout.annotations if "orb" in (a.text or "").lower()][0]

    assert _label(True) != _label(False)


def test_a_failed_break_is_marked():
    """The lesson treats it as a signal in its own right, and it is the more
    common outcome of a break on these names.
    """
    df = _daily_bars(40)
    lo, hi = float(df["low"].iloc[5]), float(df["high"].iloc[5])
    opening = _OR(df.index[5].date(), lo, hi, df.index[5])

    fig = build_interactive_chart(
        "TEST", df, opening_ranges=[opening],
        opening_range_breaks=[_ORBreak(opening.date, "long", hi, lo, df.index[9], failed=True)],
    )

    assert any("✗" in (a.text or "") for a in fig.layout.annotations)


def test_the_band_does_not_project_to_the_right_edge():
    """It bounds one day's open, not the chart."""
    df = _daily_bars(40)
    lo, hi = float(df["low"].iloc[5]), float(df["high"].iloc[5])
    opening = _OR(df.index[5].date(), lo, hi, df.index[5])

    fig = build_interactive_chart(
        "TEST", df, opening_ranges=[opening],
        opening_range_breaks=[_ORBreak(opening.date, "long", hi, lo, df.index[9])],
    )

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    assert all(s.x1 != df.index[-1] for s in rects)


# ---------------------------------------------------------------------------
# VWAP band profile (BigBeluga) -- core.vwap_band_profile
# ---------------------------------------------------------------------------
def _vwap_band_result(n=400, freq="D"):
    from market_lab.core.vwap_band_profile import compute_vwap_band_profile

    idx = pd.date_range("2025-06-01", periods=n, freq=freq)
    rng = np.random.default_rng(5)
    close = 100 + np.cumsum(rng.normal(0, 1.2, n))
    df = pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1, "close": close,
         "volume": rng.integers(500, 1500, n).astype(float)},
        index=idx,
    )
    return df, compute_vwap_band_profile(df)


def test_vwap_band_profile_draws_its_bands_and_signals():
    df, result = _vwap_band_result()

    fig = build_interactive_chart("T", df, vwap_band_profile=result)

    names = {t.name for t in fig.data if t.name}
    assert {"VWAP (rising)", "VWAP (falling)", "VWAP band"} <= names


def test_the_poc_is_bounded_to_its_own_period_not_drawn_across_the_chart():
    """`add_hline` spans the whole x-axis, which would run one period's POC
    across every other period it was never computed from."""
    df, result = _vwap_band_result()

    fig = build_interactive_chart("T", df, vwap_band_profile=result)

    pocs = [s for s in fig.layout.shapes
            if s.type == "line" and s.line.color == "#b8860b"]
    assert pocs, "expected at least one POC line"
    for shape in pocs:
        assert shape.x0 is not None and shape.x1 is not None
        assert shape.x0 != shape.x1  # a real span, not a degenerate point


def test_the_vwap_line_breaks_at_anchor_boundaries_not_at_calendar_days():
    """The reason these columns are deliberately kept out of
    `_OVERLAY_RESETS_EACH_SESSION`, which breaks on the calendar day: this
    indicator's anchor is seven months on daily bars, so day-breaking would
    shatter the line and miss every real boundary.
    """
    df, result = _vwap_band_result()
    fig = build_interactive_chart("T", df, vwap_band_profile=result)

    band = next(t for t in fig.data if t.name == "VWAP band")
    breaks = int(np.isnan(np.array(band.y, dtype=float)).sum())
    boundaries = int((result.group.diff().fillna(0) != 0).sum())

    assert breaks == boundaries
    assert breaks < 10  # nowhere near the ~260 calendar days in the frame


def test_only_a_few_periods_get_a_profile_however_many_there_are():
    """Pine's `maxSessions`. On 15-minute bars the anchor is two days, so a
    long frame is ~158 periods and drawing all of them emits thousands of
    rectangles -- which took a chart request past ten minutes."""
    df, result = _vwap_band_result(n=3000, freq="15min")
    # ~31 days of 15-minute bars against a 2-day anchor.
    assert len(result.periods) > 10, "fixture should produce many periods"
    uncapped = sum(len(p.bins) for p in result.periods)
    assert uncapped > 500, "fixture should be enough to matter"

    fig = build_interactive_chart("T", df, vwap_band_profile=result)

    rects = [s for s in fig.layout.shapes if s.type == "rect"]
    assert len(rects) < 500


def test_bin_labels_are_capped_and_never_stack_on_one_another():
    df, result = _vwap_band_result()

    fig = build_interactive_chart("T", df, vwap_band_profile=result)

    labels = [a for a in fig.layout.annotations if a.text and a.text.startswith("[+")]
    assert labels, "expected candle-delta labels"
    assert len(labels) <= 24  # 2 periods x 12 bins

    by_period: dict = {}
    for a in labels:
        by_period.setdefault(a.x, []).append(a.y)
    for ys in by_period.values():
        ys = sorted(ys)
        gaps = [b - a for a, b in zip(ys, ys[1:])]
        assert all(g > 0 for g in gaps), "labels must not share a price"

import time

import numpy as np
import pandas as pd
import pytest

from market_lab.dashboard_api import chart_service
from market_lab.dashboard_api.chart_service import OhlcvTimeoutError, UnknownIndicatorError, build_chart
from market_lab.dashboard_api.indicators_catalog import all_indicator_ids


def _fake_ohlcv(n=250, seed=0):
    rng = np.random.default_rng(seed)
    closes = 100.0 + np.cumsum(rng.normal(0.05, 1.0, n))
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {
            "open": closes - rng.normal(0, 0.3, n),
            "high": closes + np.abs(rng.normal(0.5, 0.2, n)),
            "low": closes - np.abs(rng.normal(0.5, 0.2, n)),
            "close": closes,
            "volume": rng.integers(100_000, 900_000, n),
        },
        index=idx,
    )


@pytest.fixture(autouse=True)
def _mock_ohlcv(monkeypatch):
    # The OHLCV cache is module-level, so it has to be dropped around every
    # test -- otherwise one test's monkeypatched frame gets served to the
    # next, and any test asserting on fetch counts sees zero.
    chart_service.clear_ohlcv_cache()
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv())
    yield
    chart_service.clear_ohlcv_cache()


def test_unknown_indicator_id_raises():
    with pytest.raises(UnknownIndicatorError):
        build_chart("TEST", indicator_ids=["not_a_real_indicator"])


def test_no_indicators_still_builds_a_bare_chart():
    fig = build_chart("TEST", indicator_ids=[])
    assert len(fig.data) >= 1  # at least the candlestick + volume traces


@pytest.mark.parametrize("indicator_id", all_indicator_ids())
def test_every_catalog_indicator_builds_without_raising(indicator_id):
    fig = build_chart("TEST", indicator_ids=[indicator_id])
    assert fig is not None


def test_dependent_zone_kinds_compute_without_the_dependency_also_selected():
    # breaker_blocks/unicorn depend on order_blocks/fvgs internally but
    # shouldn't require the caller to separately select those dependencies.
    assert build_chart("TEST", indicator_ids=["breaker_blocks"]) is not None
    assert build_chart("TEST", indicator_ids=["unicorn"]) is not None


def test_all_indicators_together_builds_without_raising():
    fig = build_chart("TEST", indicator_ids=all_indicator_ids())
    assert fig is not None


def test_no_data_raises_value_error(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: pd.DataFrame())
    with pytest.raises(ValueError):
        build_chart("EMPTY", indicator_ids=["structure"])


def test_hung_ohlcv_fetch_times_out_with_a_distinct_error(monkeypatch):
    # A stuck OpenD connection retries with no timeout of its own (real
    # failure mode this guards against) -- bound the test's own wait by
    # shrinking the timeout rather than actually sleeping past the real one.
    monkeypatch.setattr(chart_service, "_OHLCV_TIMEOUT_SECONDS", 0.05)

    def _hangs(symbol, **kw):
        time.sleep(2)
        return _fake_ohlcv()

    monkeypatch.setattr(chart_service, "get_ohlcv", _hangs)

    with pytest.raises(OhlcvTimeoutError):
        build_chart("SLOW", indicator_ids=[])


def test_volume_accumulation_selection_embeds_a_volume_profile_in_its_window(monkeypatch):
    # volume_accumulation/rejection may or may not fire on random synthetic
    # data -- stub the registry's detect_fn with one known TradeLevel so the
    # embedded-profile wiring itself is tested deterministically, not the
    # setup-detection logic (already covered elsewhere).
    df = _fake_ohlcv()
    window_start, window_end = df.index[10], df.index[20]

    from dataclasses import replace

    from market_lab.strategies.registry import SETUP_REGISTRY
    from market_lab.strategies.vp_playbook.setups.base import TradeLevel

    fake_level = TradeLevel(
        timestamp=window_end, price=100.0, direction="long", setup_kind="volume_accumulation",
        window_start=window_start, window_end=window_end,
    )
    # SetupDefinition is frozen -- swap the whole registry entry, not an attribute on it.
    fake_definition = replace(SETUP_REGISTRY["volume_accumulation"], detect_fn=lambda df, atr: [fake_level])
    monkeypatch.setitem(SETUP_REGISTRY, "volume_accumulation", fake_definition)

    fig = build_chart("TEST", indicator_ids=["volume_accumulation"])

    embedded_rects = [
        s for s in fig.layout.shapes
        if s.type == "rect" and s.x0 == window_start and s.fillcolor == "#4682b4"
    ]
    assert embedded_rects, "expected at least one embedded-volume-profile rect anchored at the window's start"


def test_price_overlay_indicators_write_their_columns_and_render_traces():
    fig = build_chart("TEST", indicator_ids=["sma10", "ema30", "vwap", "bollinger_bands"])

    trace_names = {t.name for t in fig.data}
    assert {"sma10", "ema30", "vwap", "vwap_upper", "vwap_lower", "bb_mid", "bb_upper", "bb_lower"} <= trace_names


def test_repeated_identical_requests_fetch_ohlcv_only_once(monkeypatch):
    # The toggle case: every indicator change refetches the whole figure, so
    # identical (symbol, ktype, lookback) requests must reuse the bars.
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(symbol), _fake_ohlcv())[1],
    )

    build_chart("TEST", indicator_ids=["sma10"])
    build_chart("TEST", indicator_ids=["sma10", "sma30"])
    build_chart("TEST", indicator_ids=["sma10", "sma30", "vwap"])

    assert len(calls) == 1


def test_cached_bars_do_not_leak_indicator_columns_between_requests(monkeypatch):
    # `build_chart` writes indicator columns onto the frame it's handed, so
    # serving the cached object itself would make a later request draw
    # overlays it never asked for (_add_price_overlays renders whatever
    # columns are present). Guards the defensive .copy() on both sides.
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv())

    build_chart("TEST", indicator_ids=["sma10", "vwap", "bollinger_bands"])
    fig = build_chart("TEST", indicator_ids=["sma30"])

    trace_names = {t.name for t in fig.data}
    assert "sma30" in trace_names
    assert not ({"sma10", "vwap", "vwap_upper", "bb_mid", "bb_upper"} & trace_names)


def test_different_symbols_and_timeframes_are_cached_separately(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append((symbol, kw.get("ktype"))), _fake_ohlcv())[1],
    )

    build_chart("AAA", indicator_ids=[])
    build_chart("BBB", indicator_ids=[])
    build_chart("AAA", ktype="15min", indicator_ids=[])
    build_chart("AAA", indicator_ids=[])  # already cached

    assert len(calls) == 3


def test_ktype_aliases_resolving_to_the_same_interval_share_a_cache_entry(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(kw.get("ktype")), _fake_ohlcv())[1],
    )

    build_chart("TEST", ktype="daily", indicator_ids=[])
    build_chart("TEST", ktype="1d", indicator_ids=[])  # same resolved interval

    assert len(calls) == 1


def test_expired_cache_entries_are_refetched(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(symbol), _fake_ohlcv())[1],
    )
    monkeypatch.setattr(chart_service, "_ohlcv_cache_ttl_seconds", lambda ktype: 0.0)

    build_chart("TEST", indicator_ids=[])
    build_chart("TEST", indicator_ids=[])

    assert len(calls) == 2


def test_empty_results_are_not_cached(monkeypatch):
    # An empty frame is usually a transient upstream failure -- caching it
    # would keep the symbol broken for the whole TTL.
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(symbol), pd.DataFrame())[1],
    )

    for _ in range(2):
        with pytest.raises(ValueError):
            build_chart("EMPTY", indicator_ids=[])

    assert len(calls) == 2


def test_intraday_cache_ttl_is_shorter_than_daily():
    assert chart_service._ohlcv_cache_ttl_seconds("1min") < chart_service._ohlcv_cache_ttl_seconds("daily")
    # Clamped into the configured band regardless of bar duration.
    assert chart_service._ohlcv_cache_ttl_seconds("1min") >= chart_service._OHLCV_CACHE_MIN_TTL_SECONDS
    assert chart_service._ohlcv_cache_ttl_seconds("1mo") <= chart_service._OHLCV_CACHE_MAX_TTL_SECONDS


def test_cache_does_not_grow_without_bound(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv(n=30))

    for i in range(chart_service._OHLCV_CACHE_MAX_ENTRIES + 10):
        build_chart(f"SYM{i}", indicator_ids=[])

    assert len(chart_service._OHLCV_CACHE) <= chart_service._OHLCV_CACHE_MAX_ENTRIES


def test_vwap_bands_have_real_width_on_daily_bars():
    # Regression guard: reset_period="D" on daily bars puts exactly one bar
    # in every group, collapsing VWAP onto that bar's own typical price and
    # zeroing the standard deviation -- the bands render as invisible
    # zero-width lines sitting exactly on the VWAP line.
    fig = build_chart("TEST", indicator_ids=["vwap"])

    by_name = {t.name: t for t in fig.data if t.name in ("vwap", "vwap_upper", "vwap_lower")}
    widths = [
        u - lo
        for u, lo in zip(by_name["vwap_upper"].y, by_name["vwap_lower"].y)
        if u is not None and lo is not None and u == u and lo == lo
    ]
    assert widths, "expected at least one bar with defined bands"
    assert max(widths) > 0.0, "VWAP bands collapsed to zero width"


def test_vwap_line_does_not_simply_track_each_bars_own_typical_price():
    # The same bug seen from the other side: a per-bar VWAP equals hlc3 of
    # that bar exactly, which makes the "indicator" a copy of price.
    fig = build_chart("TEST", indicator_ids=["vwap"])

    df = _fake_ohlcv()
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    vwap_trace = next(t for t in fig.data if t.name == "vwap")
    matches = sum(
        1 for x, y in zip(vwap_trace.x, vwap_trace.y)
        if y is not None and y == y and abs(y - typical.get(pd.Timestamp(x), float("nan"))) < 1e-9
    )
    assert matches < len(typical) / 2, "VWAP is tracking each bar's own typical price"


def test_long_period_moving_averages_are_suppressed_without_enough_warmup(monkeypatch):
    # 60 bars can't support a real 180-period average. `sma` already
    # suppresses this via min_periods; `ema` (ewm, which emits from bar 1)
    # must not draw a misleading near-flat line where sma draws nothing.
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv(n=60))

    fig = build_chart("TEST", indicator_ids=["sma180", "ema180", "sma30", "ema30"])

    trace_names = {t.name for t in fig.data}
    assert "sma180" not in trace_names
    assert "ema180" not in trace_names
    # The shorter presets still have plenty of warmup at 60 bars.
    assert {"sma30", "ema30"} <= trace_names


def test_unselected_sma_ema_presets_are_not_computed():
    fig = build_chart("TEST", indicator_ids=["sma10"])

    trace_names = {t.name for t in fig.data}
    assert "sma10" in trace_names
    assert not ({"sma30", "sma60", "sma180", "ema10", "ema30", "ema60", "ema180"} & trace_names)


def test_trend_projection_renders_a_fit_and_forecast_trace():
    fig = build_chart("TEST", indicator_ids=["trend_projection"])

    trace_names = {t.name for t in fig.data}
    assert "Trend projection (fit)" in trace_names
    assert "Trend projection (forecast)" in trace_names


def test_subchart_indicators_each_add_their_own_panel():
    fig = build_chart("TEST", indicator_ids=["rsi", "macd", "volume_delta", "cvd"])

    trace_names = {t.name for t in fig.data}
    assert {"RSI(14)", "MACD", "Signal", "MACD Hist", "Volume Delta", "CVD"} <= trace_names


def test_cvd_alone_still_works_without_volume_delta_also_selected():
    # cvd depends on volume_delta internally but shouldn't require the
    # caller to separately select it -- same convention as
    # breaker_blocks/unicorn depending on order_blocks/fvgs.
    fig = build_chart("TEST", indicator_ids=["cvd"])

    trace_names = {t.name for t in fig.data}
    assert "CVD" in trace_names
    assert "Volume Delta" not in trace_names  # not drawn as its own panel unless also requested


_FAKE_MULTI_TF_DAYS = 20  # comfortably more than RSI(14)'s warmup, so a well-defined value exists mid-series


def _fake_ohlcv_by_ktype(symbol, ktype="daily", **kw):
    """ktype-aware fake OHLCV: intraday (15-min, 6 bars/session) bars whose
    close increases every bar, or daily bars (one per calendar day) whose
    close increases by a much larger step -- lets tests tell whether an
    indicator was computed on the finer or coarser series just by looking
    at how often its value actually changes.
    """
    from market_lab.core.ktypes import resolve_ktype

    if resolve_ktype(ktype) == "K_DAY":
        idx = pd.date_range("2025-01-01", periods=_FAKE_MULTI_TF_DAYS, freq="D")
        closes = 1000.0 + np.arange(len(idx)) * 10.0
    else:
        idx = pd.DatetimeIndex([
            pd.Timestamp("2025-01-01") + pd.Timedelta(days=d, hours=10, minutes=15 * i)
            for d in range(_FAKE_MULTI_TF_DAYS) for i in range(6)
        ])
        closes = 100.0 + np.arange(len(idx)) * 0.1

    return pd.DataFrame(
        {
            "open": closes, "high": closes + 0.5, "low": closes - 0.5, "close": closes,
            "volume": np.full(len(idx), 1000.0),
        },
        index=idx,
    )


def test_cross_timeframe_indicator_is_forward_filled_flat_across_each_higher_timeframe_bar(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(kw.get("ktype")), _fake_ohlcv_by_ktype(symbol, **kw))[1],
    )

    fig = build_chart("TEST", ktype="15min", indicator_ids=["rsi"], indicator_ktype="daily")

    assert calls.count("15min") == 1
    assert calls.count("daily") == 1  # a genuinely separate fetch happened for the indicator timeframe

    rsi_trace = next(t for t in fig.data if t.name == "RSI(14)")
    # Day index 16 (well past RSI(14)'s warmup) has a well-defined Daily
    # RSI value -- with it forward-filled onto 15-min bars, all of that
    # day's real bars must share the exact same value. Filtered by actual
    # date (not position) since `_line_xy_with_session_breaks` pads in
    # extra break points between sessions -- one of which (the break
    # *starting* the day16->day17 gap) happens to date-normalize to day16
    # itself (its midpoint sits before midnight), so NaNs are excluded
    # rather than asserted away entirely.
    day16 = pd.Timestamp("2025-01-01") + pd.Timedelta(days=16)
    day16_values = {
        y for x, y in zip(rsi_trace.x, rsi_trace.y)
        if pd.Timestamp(x).normalize() == day16 and not (isinstance(y, float) and y != y)
    }
    assert len(day16_values) == 1


def test_cross_timeframe_indicator_renders_as_a_step_line(monkeypatch):
    monkeypatch.setattr(chart_service, "get_ohlcv", lambda symbol, **kw: _fake_ohlcv_by_ktype(symbol, **kw))

    # CVD is a line too (a running total, not a per-bar quantity), so it
    # steps along with the other line-based sub-charts.
    fig = build_chart("TEST", ktype="15min", indicator_ids=["rsi", "macd", "cvd"], indicator_ktype="daily")

    for name in ("RSI(14)", "MACD", "Signal", "CVD"):
        trace = next(t for t in fig.data if t.name == name)
        assert trace.line.shape == "hv"


def test_same_resolved_timeframe_skips_the_extra_fetch_and_stepped_rendering(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(kw.get("ktype")), _fake_ohlcv_by_ktype(symbol, **kw))[1],
    )

    # "1d" and "daily" both resolve to K_DAY -- must be treated as the same
    # timeframe (no second fetch, no forward-fill/step rendering).
    fig = build_chart("TEST", ktype="daily", indicator_ids=["rsi"], indicator_ktype="1d")

    assert calls.count("daily") == 1
    assert "1d" not in calls

    rsi_trace = next(t for t in fig.data if t.name == "RSI(14)")
    assert rsi_trace.line.shape in (None, "linear")


def test_indicator_ktype_same_as_main_chart_is_a_no_op(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chart_service, "get_ohlcv",
        lambda symbol, **kw: (calls.append(kw.get("ktype")), _fake_ohlcv_by_ktype(symbol, **kw))[1],
    )

    build_chart("TEST", ktype="15min", indicator_ids=["rsi"], indicator_ktype="15min")

    assert calls == ["15min"]  # no separate indicator fetch triggered


def test_selecting_many_patterns_runs_detection_only_once(monkeypatch):
    # One detection pass finds every pattern, so selecting N of them must
    # not cost N passes -- the mistake the sibling probability module makes.
    calls = []
    real = chart_service.CandlestickPatternDetector

    class _Counting(real):
        def detect_all_patterns(self):
            calls.append(1)
            return super().detect_all_patterns()

    monkeypatch.setattr(chart_service, "CandlestickPatternDetector", _Counting)

    build_chart("TEST", indicator_ids=["hammer", "bullish_engulfing", "morning_star", "evening_star"])

    assert len(calls) == 1


def test_pattern_ids_all_map_to_a_real_detector_name():
    # A typo in the id -> pattern_name map would silently render nothing.
    from market_lab.core.patterns.candlestick_patterns import PATTERN_SPANS

    assert set(chart_service._PATTERN_IDS.values()) <= set(PATTERN_SPANS)


def test_selecting_one_pattern_does_not_draw_the_others():
    fig = build_chart("TEST", indicator_ids=["bullish_engulfing"])

    hovered = [t for t in fig.data if t.name in ("Bullish pattern", "Bearish pattern")]
    names = {n for t in hovered for n in (t.text or ())}
    assert names <= {"Bullish Engulfing"}


def _fake_trades(rows):
    return pd.DataFrame(rows, columns=["ticker", "side", "trade_date", "shares", "price"])


def test_portfolio_trades_are_drawn_for_the_charted_symbol(monkeypatch):
    monkeypatch.setattr(
        chart_service, "_list_trades",
        lambda symbol: _fake_trades([
            ("TEST", "BUY", "2025-02-01", 400, 101.5),
            ("TEST", "SELL", "2025-03-01", 150, 104.0),
        ]),
    )

    fig = build_chart("TEST", indicator_ids=["portfolio_trades"])

    names = {t.name for t in fig.data if (t.name or "").startswith(("Buy", "Sell"))}
    assert names == {"Buy (1)", "Sell (1)"}


def test_trades_outside_the_loaded_window_are_dropped(monkeypatch):
    # Snapping to the nearest bar would otherwise pile every out-of-range
    # trade onto the first or last candle.
    monkeypatch.setattr(
        chart_service, "_list_trades",
        lambda symbol: _fake_trades([
            ("TEST", "BUY", "2015-01-01", 100, 10.0),   # long before the window
            ("TEST", "BUY", "2025-02-01", 400, 101.5),  # inside it
            ("TEST", "BUY", "2099-01-01", 100, 10.0),   # long after
        ]),
    )

    fig = build_chart("TEST", indicator_ids=["portfolio_trades"])

    buys = next(t for t in fig.data if (t.name or "").startswith("Buy"))
    assert len(buys.x) == 1


def test_trades_are_not_fetched_unless_the_indicator_is_selected(monkeypatch):
    calls = []
    monkeypatch.setattr(chart_service, "_list_trades", lambda symbol: (calls.append(symbol), _fake_trades([]))[1])

    build_chart("TEST", indicator_ids=["sma10"])
    assert calls == []

    build_chart("TEST", indicator_ids=["portfolio_trades"])
    assert calls == ["TEST"]


def test_an_unreadable_ledger_costs_the_markers_not_the_chart(monkeypatch):
    def _boom(symbol):
        raise RuntimeError("ledger unavailable")

    monkeypatch.setattr(chart_service, "_list_trades", _boom)

    fig = build_chart("TEST", indicator_ids=["portfolio_trades"])

    assert fig is not None  # chart still builds
    assert not [t for t in fig.data if (t.name or "").startswith(("Buy", "Sell"))]


def test_resting_liquidity_draws_levels_and_labels_only_the_unswept():
    fig = build_chart("TEST", indicator_ids=["resting_liquidity"])

    lines = [s for s in fig.layout.shapes if s.type == "line"]
    labels = [a.text for a in fig.layout.annotations if a.text in ("BSL", "SSL")
              or a.text.startswith(("BSL ", "SSL "))]
    assert lines, "expected at least one liquidity level on this fixture"
    assert len(labels) < len(lines)  # swept levels are drawn but not labelled


def test_resting_liquidity_survives_a_structure_failure(monkeypatch):
    # It needs `swings`; if structure analysis dies the chart must still build.
    monkeypatch.setattr(
        chart_service, "analyze_structure",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("structure unavailable")),
    )

    assert build_chart("TEST", indicator_ids=["resting_liquidity"]) is not None


# ------------------------------------------------- S/R map (lesson 14)

def test_sr_map_fetches_the_higher_timeframes_it_needs(monkeypatch):
    """The lesson's whole claim is higher-timeframe visibility, so a 15-min
    chart must actually go and get Daily and 4H bars."""
    seen = []

    def _record(symbol, **kw):
        seen.append(kw.get("ktype"))
        return _fake_ohlcv()

    monkeypatch.setattr(chart_service, "get_ohlcv", _record)
    build_chart("X", ktype="15min", indicator_ids=["sr_map"])
    assert "daily" in seen
    assert "4h" in seen


def test_sr_map_on_a_daily_chart_does_not_fetch_anything_finer(monkeypatch):
    """Drawing 4H levels on a Daily chart would mark levels finer than the
    chart being read -- the opposite of the exercise."""
    seen = []

    def _record(symbol, **kw):
        seen.append(kw.get("ktype"))
        return _fake_ohlcv()

    monkeypatch.setattr(chart_service, "get_ohlcv", _record)
    build_chart("X", ktype="daily", indicator_ids=["sr_map"])
    assert "4h" not in seen


def test_a_failed_higher_timeframe_fetch_still_returns_a_chart(monkeypatch):
    def _fails_on_4h(symbol, **kw):
        if kw.get("ktype") == "4h":
            raise RuntimeError("no 4h data for this symbol")
        return _fake_ohlcv()

    monkeypatch.setattr(chart_service, "get_ohlcv", _fails_on_4h)
    fig = build_chart("X", ktype="15min", indicator_ids=["sr_map"])
    assert fig is not None


def test_no_extra_fetches_happen_when_sr_map_is_not_selected(monkeypatch):
    """The performance guarantee: users who never tick it pay nothing."""
    calls = []

    def _record(symbol, **kw):
        calls.append(kw.get("ktype"))
        return _fake_ohlcv()

    monkeypatch.setattr(chart_service, "get_ohlcv", _record)
    build_chart("X", ktype="15min", indicator_ids=["structure"])
    assert len(calls) == 1, f"expected one fetch, got {calls}"


def test_the_wave_count_dispatch_passes_the_bars(monkeypatch):
    """`bars` is what makes a truncation reachable (Lesson 12) -- the
    sub-count inside wave 5 needs the frame, and without it the detector
    falls back to rejecting truncated counts silently.
    """
    seen = {}

    def _spy(swings, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(chart_service, "find_wave_counts", _spy)
    build_chart("TEST", indicator_ids=["wave_count"])

    assert seen.get("bars") is not None


# ---------------------------------------------------------------------------
# Subchart registry consistency
# ---------------------------------------------------------------------------
def test_every_subchart_id_is_registered_in_all_three_places():
    """A bottom panel needs three registrations that nothing links together.

    Miss `_SUBCHART_ORDER` and `subcharts.sort(key=_SUBCHART_ORDER.index)`
    raises a bare `ValueError`, which `app.py` maps to a **404 "no data"** --
    an error that sends you looking at the data source rather than at a
    missing list entry. Miss `_SUBCHART_RENDERERS` and the row is allocated
    and left blank, which looks like a broken indicator.

    Same class of bug as the `_measured`/`_research` split in `claude_routes`,
    and the same fix: assert the registries agree.
    """
    from market_lab.core.plotly_charts import _SUBCHART_RENDERERS
    from market_lab.dashboard_api.chart_service import _SUBCHART_ORDER
    from market_lab.dashboard_api.indicators_catalog import INDICATORS

    ordered = set(_SUBCHART_ORDER)
    rendered = set(_SUBCHART_RENDERERS)
    catalogued = {i["id"] for i in INDICATORS}

    assert ordered == rendered, (
        "_SUBCHART_ORDER and _SUBCHART_RENDERERS disagree: "
        f"order-only={sorted(ordered - rendered)} renderer-only={sorted(rendered - ordered)}"
    )
    assert ordered <= catalogued, (
        f"subcharts missing from the indicator catalog: {sorted(ordered - catalogued)}"
    )


def test_a_subchart_missing_from_the_order_list_would_be_caught():
    """Proves the test above is not vacuous: the failure it guards against
    really is a raise, not a silent skip."""
    from market_lab.dashboard_api.chart_service import _SUBCHART_ORDER

    with pytest.raises(ValueError):
        sorted(["volume", "not_registered"], key=_SUBCHART_ORDER.index)


def test_capital_flow_writes_its_columns_and_registers_its_panel(monkeypatch):
    """The panel is appended only once its backing columns land, which is what
    keeps `subcharts` in sync with what is actually on the frame."""
    import pandas as pd

    from market_lab.dashboard_api import chart_service

    def _attach(df, symbol):
        df["capital_flow_main"] = 1.0
        df["capital_flow_small"] = -1.0

    monkeypatch.setattr(chart_service, "_attach_capital_flow", _attach)

    fig = build_chart("AAPL", indicator_ids=["capital_flow"])

    assert {"Institutional flow", "Retail flow"} <= {t.name for t in fig.data if t.name}


def test_a_market_without_capital_flow_gets_no_panel_rather_than_an_empty_one(monkeypatch):
    """An ASX name has no AU entitlement at all. A blank panel would read as
    "no flow today" instead of "this feed does not reach here"."""
    from market_lab.dashboard_api import chart_service

    # The real helper returns without writing columns when uncovered.
    monkeypatch.setattr(chart_service, "_attach_capital_flow", lambda df, symbol: None)

    fig = build_chart("ZIP.AX", indicator_ids=["capital_flow"])

    assert "Institutional flow" not in {t.name for t in fig.data if t.name}


def test_a_failing_capital_flow_fetch_costs_only_its_own_panel(monkeypatch):
    """The per-indicator guard: a gateway problem must not take the chart."""
    from market_lab.dashboard_api import chart_service

    def boom(df, symbol):
        raise RuntimeError("gateway down")

    monkeypatch.setattr(chart_service, "_attach_capital_flow", boom)

    fig = build_chart("AAPL", indicator_ids=["capital_flow", "volume"])

    assert fig.data  # the chart still built


def test_the_ohlcv_cache_does_not_serve_a_regular_frame_to_an_extended_request(monkeypatch):
    """Without session in the key, an extended-hours chart is served whatever
    regular-hours frame happens to be cached -- and nothing on screen would
    reveal it."""
    from market_lab.dashboard_api import chart_service

    def fake(symbol, *, ktype, lookback_days, session="rth", **kw):
        n = 200 if session == "eth" else 80
        idx = pd.date_range("2026-09-15 09:30", periods=n, freq="15min")
        return pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                             "volume": 1.0}, index=idx)

    monkeypatch.setattr(chart_service, "get_ohlcv", fake)
    chart_service._OHLCV_CACHE.clear()

    rth = chart_service._fetch_ohlcv_with_timeout("AAPL", "15min", 5, "rth")
    eth = chart_service._fetch_ohlcv_with_timeout("AAPL", "15min", 5, "eth")

    assert len(rth) == 80 and len(eth) == 200


def test_an_extended_hours_chart_says_so_in_its_title(monkeypatch):
    """The candles look identical; only the session boundaries differ. A
    chart that does not announce it invites reading one as the other."""
    fig = build_chart("AAPL", ktype="15min", lookback_days=5, session="eth")

    assert "extended hours" in fig.layout.title.text
    assert "extended hours" not in build_chart("AAPL", ktype="15min", lookback_days=5).layout.title.text

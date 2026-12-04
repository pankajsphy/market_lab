"""Orchestrates a dashboard chart request: fetch OHLCV, run only the
detectors the caller actually asked for, hand everything to
`core.plotly_charts.build_interactive_chart`. No detection logic lives here
-- it's all a dispatch layer over what `core`/`strategies` already provide.

Some zone kinds depend on others (Breaker Blocks need Order Blocks; Unicorn
needs both Breaker Blocks and Fair Value Gaps; Order Blocks/Mitigation Blocks
need structure events) -- those dependencies are always computed internally
when needed, regardless of whether the caller also asked for the dependency
itself to be drawn.

Each requested indicator is computed independently and a failure in one
doesn't take down the whole request -- the same "one bad thing doesn't kill
the batch" convention as `screener/fundamentals.py`/`pipeline.py`.
"""

from __future__ import annotations

import logging
import threading
import time

import pandas as pd
import plotly.graph_objects as go

from market_lab.core import pd_array
from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import (
    bollinger_bands,
    cumulative_volume_delta,
    ema,
    linear_trend_projection,
    macd,
    rsi,
    sma,
    volume_delta,
    vwap_bands,
)
from market_lab.core.ktypes import MINUTES_PER_BAR, resolve_ktype
from market_lab.core.plotly_charts import TradeMarker, build_interactive_chart
from market_lab.core.structure import (
    analyze_structure,
    classify_structural_protection,
    compute_previous_week_high_low,
    find_swing_failure_patterns,
)
from market_lab.core.patterns.candlestick_patterns import CandlestickPatternDetector
from market_lab.core.liquidity import find_liquidity_levels
from market_lab.core.divergence import cluster_divergences, find_divergences, oscillator_series
from market_lab.core.sfp_liquidity import find_sfp_liquidity_combos
from market_lab.core.trendlines import find_swing_trendlines
from market_lab.core.periods import coarser_periods
from market_lab.core.sr_map import build_sr_map
from market_lab.core.volume_nodes import NODE_BINS, compute_period_pocs, find_volume_nodes
from market_lab.core.waves import find_wave_counts
from market_lab.core.smc_luxalgo import (
    compute_premium_discount_zones as smc_compute_premium_discount_zones,
    compute_prior_period_high_low as smc_compute_prior_period_high_low,
    compute_strong_weak_high_low as smc_compute_strong_weak_high_low,
    detect_structure_events as smc_detect_structure_events,
    find_equal_highs_lows as smc_find_equal_highs_lows,
    find_fair_value_gaps as smc_find_fair_value_gaps,
    find_leg_pivots as smc_find_leg_pivots,
    find_order_blocks as smc_find_order_blocks,
)
from market_lab.core.trend_matrix import compute_trend_matrix
from market_lab.core.volume_profile import compute_volume_profile
from market_lab.core.vwap_band_profile import compute_vwap_band_profile
from market_lab.data.router import OhlcvTimeoutError as _RouterOhlcvTimeoutError, get_ohlcv, run_with_timeout
from market_lab.portfolio.db import PortfolioDB
from market_lab.scanning.structure_ext import classify_swing_strength
from market_lab.strategies.registry import SETUP_REGISTRY

from .indicators_catalog import is_known

logger = logging.getLogger(__name__)

# Fixed SMA/EMA period presets, each its own independent toggle (sma10,
# ema10, sma30, ema30, ...) -- matches how every other indicator in this
# app works (no per-indicator parameter inputs exist in the frontend).
_SMA_EMA_PERIODS = [10, 30, 60, 180]


def _vwap_reset_period(index) -> str | None:
    """Pick `core.indicators.vwap_bands`' `reset_period` from the chart's own
    bar spacing.

    VWAP resets per session, which is what makes it VWAP -- but `"D"` is
    only the right *expression* of that on intraday bars. On a daily chart
    each bar is already its own calendar day, so a daily reset puts exactly
    one bar in every group: VWAP collapses to that bar's own typical price
    (a line that hugs price exactly and says nothing) and the standard
    deviation is identically zero, making the bands invisible. So the reset
    period steps up with the timeframe, keeping enough bars per group for
    the accumulation and its bands to mean something.
    """
    index = pd.DatetimeIndex(index)
    if len(index) < 2:
        return None
    spacing = pd.Series(index).diff().median()
    if spacing < pd.Timedelta(days=1):
        return "D"  # intraday -- the classic per-session VWAP
    if spacing < pd.Timedelta(days=7):
        return "M"  # daily bars -- roughly 20+ bars per group
    if spacing < pd.Timedelta(days=28):
        return "Y"  # weekly bars -- roughly 52 per group
    return None  # monthly or coarser -- accumulate across the whole window


# Catalog id -> the exact `pattern_name` the detector emits. Detection is
# all-or-nothing (one pass finds every pattern), so this is only used to
# filter the results down to what was actually ticked.
_PATTERN_IDS = {
    "hammer": "Hammer",
    "inverted_hammer": "Inverted Hammer",
    "shooting_star": "Shooting Star",
    "hanging_man": "Hanging Man",
    "dragonfly_doji": "Dragonfly Doji",
    "gravestone_doji": "Gravestone Doji",
    "bullish_marubozu": "Bullish Marubozu",
    "bearish_marubozu": "Bearish Marubozu",
    "bullish_engulfing": "Bullish Engulfing",
    "bearish_engulfing": "Bearish Engulfing",
    "piercing_line": "Piercing Line",
    "dark_cloud_cover": "Dark Cloud Cover",
    "bearish_sash": "Bearish Sash",
    "upside_tasuki_gap": "Upside Tasuki Gap",
    "downside_tasuki_gap": "Downside Tasuki Gap",
    "morning_star": "Morning Star",
    "evening_star": "Evening Star",
    "three_white_soldiers": "Three White Soldiers",
    "three_black_crows": "Three Black Crows",
    "rising_three_methods": "Rising Three Methods",
    "falling_three_methods": "Falling Three Methods",
}


# Read-only handle on the portfolio ledger, so the chart can mark up your own
# executed trades. Module-level (and lazily built) so tests can monkeypatch
# it, the same convention as `get_ohlcv` above.
_portfolio_db: PortfolioDB | None = None


def _list_trades(symbol: str):
    """This symbol's executed trades, newest schema straight from the ledger.

    Returns an empty frame rather than raising when the ledger is missing or
    unreadable -- an unavailable portfolio should cost you the markers, not
    the whole chart.
    """
    global _portfolio_db
    if _portfolio_db is None:
        _portfolio_db = PortfolioDB()
    return _portfolio_db.list_trades(ticker=symbol, adjusted=True)


# `sfp_liquidity_combo` is here as well as in the structure overlays on
# purpose: one toggle draws every combo the detector found *and* the
# entry levels the registered setup would actually take. The gap between
# them is the confirmation and higher-timeframe filter Lesson 13 insists
# on, which is easier to see than to describe.
_DIVERGENCE_OSCILLATORS = ("rsi", "macd", "cvd", "obv", "stoch", "mfi")

_SETUP_LEVEL_IDS = {"volume_accumulation", "trend", "rejection", "sfp_liquidity_combo"}
_EMBEDDED_PROFILE_SETUP_IDS = {"volume_accumulation", "rejection"}
_OHLCV_TIMEOUT_SECONDS = 15

# LuxAlgo "Smart Money Concepts" -- see core.smc_luxalgo. Internal
# structure/order blocks use the source script's "internal" leg size (5,
# hardcoded there); swing structure/order blocks/strong-weak/premium-
# discount all share the "swing" leg size (`swingsLengthInput`, default 50).
_SMC_INTERNAL_LEG_SIZE = 5
_SMC_SWING_LEG_SIZE = 50
_SMC_EQUAL_HL_SIZE = 3
_SMC_EQUAL_HL_THRESHOLD = 0.1
_SMC_ATR_LENGTH = 200
_NEEDS_SMC_INTERNAL = {"smc_internal_structure", "smc_internal_order_blocks"}
_NEEDS_SMC_SWING = {
    "smc_swing_structure", "smc_swing_order_blocks", "smc_strong_weak", "smc_premium_discount",
}


# Short-lived OHLCV cache, keyed on (symbol, resolved ktype, lookback_days).
#
# Every indicator toggle in the dashboard re-requests the whole figure (the
# backend composes a complete Plotly figure, so there's no "same bars, one
# more line" request), and each of those used to mean a fresh yfinance call
# or a full OpenD connect/fetch/close cycle -- ~0.9s of network for what is
# often microseconds of arithmetic on bars the server just had. Toggling is
# the dominant interaction in the Chart Explorer, so those fetches collapse
# onto one here.
#
# Bounded and TTL'd rather than a plain `lru_cache`: market data goes stale,
# and an unbounded cache keyed partly on user input is a memory leak.
_OHLCV_CACHE: dict[tuple, tuple[float, object]] = {}
_OHLCV_CACHE_LOCK = threading.Lock()
_OHLCV_CACHE_MAX_ENTRIES = 32
# Never serve bars staler than a quarter of one bar's own duration, clamped
# to a sane band -- so a 1-min chart re-fetches within 30s while a daily
# chart (whose last bar barely moves) reuses its data for up to 15 minutes.
_OHLCV_CACHE_MIN_TTL_SECONDS = 30.0
_OHLCV_CACHE_MAX_TTL_SECONDS = 900.0


def _ohlcv_cache_ttl_seconds(ktype: str) -> float:
    minutes_per_bar = MINUTES_PER_BAR.get(resolve_ktype(ktype), 1440)
    quarter_bar = minutes_per_bar * 60.0 / 4.0
    return min(max(quarter_bar, _OHLCV_CACHE_MIN_TTL_SECONDS), _OHLCV_CACHE_MAX_TTL_SECONDS)


def clear_ohlcv_cache() -> None:
    """Drop every cached OHLCV series. Exposed for tests (a module-level
    cache would otherwise leak one test's monkeypatched data into the next).
    """
    with _OHLCV_CACHE_LOCK:
        _OHLCV_CACHE.clear()


def _fetch_ohlcv_with_timeout(symbol: str, ktype: str, lookback_days: int, session: str = "rth"):
    """`get_ohlcv` (the module-level name above, so tests can monkeypatch
    it) bounded by `_OHLCV_TIMEOUT_SECONDS` via the shared
    `data.router.run_with_timeout` helper, behind the short-lived
    `_OHLCV_CACHE` above. Re-raises this module's own `OhlcvTimeoutError`
    (a `ValueError`, matching the 400/404 exception family `app.py` maps
    for this route) instead of the shared helper's `TimeoutError` subclass.

    Always returns a *copy* of the cached frame: `build_chart` writes
    indicator columns straight onto the DataFrame it gets back (`df["sma10"]
    = ...`), so handing out the cached object itself would let one request's
    indicators leak into the next -- drawing overlays the caller never asked
    for, since `_add_price_overlays` renders whatever columns it finds.
    """
    try:
        # Session is part of the key, not an afterthought: without it an
        # extended-hours request is served the regular-hours frame that
        # happens to be cached, and the chart is quietly wrong in a way
        # nothing on screen would reveal.
        key = (symbol, resolve_ktype(ktype), lookback_days, session)
    except ValueError:
        key = None  # unknown interval -- let get_ohlcv raise on it, uncached

    if key is not None:
        with _OHLCV_CACHE_LOCK:
            entry = _OHLCV_CACHE.get(key)
            if entry is not None:
                cached_at, cached_df = entry
                if time.monotonic() - cached_at < _ohlcv_cache_ttl_seconds(ktype):
                    return cached_df.copy()
                del _OHLCV_CACHE[key]

    try:
        df = run_with_timeout(
            get_ohlcv, symbol, ktype=ktype, lookback_days=lookback_days, session=session,
            timeout_seconds=_OHLCV_TIMEOUT_SECONDS,
        )
    except _RouterOhlcvTimeoutError as exc:
        raise OhlcvTimeoutError(
            f"Timed out fetching data for {symbol!r} after {_OHLCV_TIMEOUT_SECONDS}s -- "
            "if this is a NASDAQ/US symbol, check that the Moomoo/Futu OpenD gateway is running."
        ) from exc

    # Only cache real data -- an empty result is usually a transient upstream
    # failure, and caching it would keep the symbol broken for the whole TTL.
    if key is not None and df is not None and not df.empty:
        with _OHLCV_CACHE_LOCK:
            if len(_OHLCV_CACHE) >= _OHLCV_CACHE_MAX_ENTRIES:
                oldest = min(_OHLCV_CACHE, key=lambda k: _OHLCV_CACHE[k][0])
                del _OHLCV_CACHE[oldest]
            _OHLCV_CACHE[key] = (time.monotonic(), df.copy())

    return df


# The S/R map's higher-timeframe tiers, coarsest first. Fetched separately
# and projected onto whatever chart is being viewed, because Lesson 14's
# central claim is that a level only counts if it is visible on Daily/4H.
#
# `4h` has no native yfinance interval -- `data.router` fetches 60m and
# resamples, and caps AU 60m lookback at 729 days. Keep 4h's window well
# under that or `clamp_yfinance_lookback` warns on every single render.
_SR_MAP_TIERS = (("1d", "daily"), ("4h", "4h"))
_SR_MAP_LOOKBACK_DAYS = {"daily": 730, "4h": 180}
_SR_MAP_MIN_BARS = 60


def _key_level_clusters(df, swings, events, atr_series):
    """Prices where several independent families of level agree (lesson 16).

    Everything is computed from the chart's own frame -- no extra fetch. The
    S/R contribution is the *pruned* lesson-14 map rather than every raw
    level, for the reason `key_levels.build_key_levels` states: the unpruned
    list is a third of the input for no gain in what survives to three
    families.
    """
    from market_lab.core import key_levels as kl
    from market_lab.core.liquidity import find_liquidity_levels
    from market_lab.core.pd_array import (
        compute_dealing_range,
        find_fair_value_gaps,
        find_order_blocks,
    )
    from market_lab.core.sr_map import frames_from_single

    as_of = df.index[-1]
    profile = compute_volume_profile(df, num_bins=NODE_BINS)
    nodes = find_volume_nodes(profile) if profile is not None else []

    levels = []
    levels += kl.from_prior_period(df)
    levels += kl.from_period_pocs(compute_period_pocs(df, num_bins=NODE_BINS))
    levels += kl.from_volume_nodes(nodes, known_from=as_of)
    levels += kl.from_profile(profile, known_from=as_of)
    frames = frames_from_single(df)
    if frames:
        levels += kl.from_sr_levels(build_sr_map(frames))
    levels += kl.from_liquidity(find_liquidity_levels(df, swings), index=df.index)
    levels += kl.from_zones(
        list(find_order_blocks(df, events))
        + list(find_fair_value_gaps(df, max_gaps_per_side=len(df))),
        as_of=as_of,
    )
    levels += kl.from_dealing_range(compute_dealing_range(swings), known_from=as_of)

    atr_now = float(atr_series.iloc[-1]) if atr_series is not None and len(atr_series) else None
    if not atr_now or atr_now != atr_now:
        return []
    clusters = kl.build_key_levels(levels, atr=atr_now, as_of=as_of, index=df.index)
    return kl.top_key_levels(clusters, float(df["close"].iloc[-1]))


def _sr_map_frames(symbol: str, ktype: str, lookback_days: int, df):
    """Frames for `build_sr_map`, coarsest first.

    Only tiers strictly *coarser* than the chart are fetched, plus the chart
    itself. Drawing 4H levels onto a Daily chart would mark levels finer than
    the chart being read, which is the opposite of the exercise -- so a Daily
    chart gets one tier and `build_sr_map` backfills its budget from it.

    Each tier is fetched independently and failure is survivable: a symbol
    with no 4H history (thin ASX names) simply gets a two-tier map.
    """
    chart_ktype = resolve_ktype(ktype)
    chart_minutes = MINUTES_PER_BAR.get(chart_ktype, 1440)

    frames: dict = {}
    for label, tier_ktype in _SR_MAP_TIERS:
        resolved = resolve_ktype(tier_ktype)
        if resolved == chart_ktype:
            frames[label] = df
            return frames  # nothing below the chart's own tier is wanted
        if MINUTES_PER_BAR.get(resolved, 1440) < chart_minutes:
            continue  # finer than the chart -- not a higher timeframe
        try:
            alt = _fetch_ohlcv_with_timeout(
                symbol, tier_ktype, max(lookback_days, _SR_MAP_LOOKBACK_DAYS[tier_ktype])
            )
        except Exception:
            logger.exception(
                "sr_map: %s tier unavailable for %s -- continuing without it",
                tier_ktype, symbol,
            )
            continue
        if alt is None or alt.empty or len(alt) < _SR_MAP_MIN_BARS:
            continue
        alt.columns = [str(c).lower() for c in alt.columns]
        frames[label] = alt

    frames["chart"] = df
    return frames


_NEEDS_STRUCTURE = {
    "structure", "order_blocks", "mitigation_blocks", "breaker_blocks", "unicorn",
    "dealing_range", "swing_strength", "structural_swing_quality", "swing_failure_pattern",
    "ob_fvg_confluence", "entry_zones", "resting_liquidity", "wave_count",
    "sfp_liquidity_combo", "key_level_stacks", "wave_entries", "opening_range",
    "channel",
    *(f"{osc}_divergence" for osc in _DIVERGENCE_OSCILLATORS),
}
_NEEDS_FVGS = {"fair_value_gap", "unicorn", "ob_fvg_confluence", "sfp_liquidity_combo",
               "key_level_stacks"}
_NEEDS_ORDER_BLOCKS = {
    "order_blocks", "breaker_blocks", "unicorn", "ob_fvg_confluence", "entry_zones",
    "sfp_liquidity_combo", "key_level_stacks",
}
_NEEDS_BREAKERS = {"breaker_blocks", "unicorn", "entry_zones"}
_NEEDS_ATR = _SETUP_LEVEL_IDS | {"swing_strength", "key_level_stacks", "opening_range"}

# Bottom sub-chart panels, rendered below Price in this fixed order
# regardless of the order the caller requests them in -- keeps the panel
# stack visually consistent across requests. "volume" sits first (directly
# under Price, the traditional convention) but -- like the others -- is now
# a real, independent toggle rather than an always-on panel.
_SUBCHART_ORDER = ["volume", "rsi", "macd", "volume_delta", "capital_flow", "cvd", "nwo"]

# The subset of _SUBCHART_ORDER that can be computed on a *different*
# timeframe than the main chart (indicator_ktype) -- "volume" is
# deliberately excluded: it always reflects the main chart's own bars,
# since a Volume panel bar-aligned to a different candle interval than the
# price panel above it would look mismatched, not merely "higher-timeframe".
_CROSS_TIMEFRAME_SUBCHART_IDS = {"rsi", "macd", "volume_delta", "cvd", "nwo"}

# Floor for the *separately fetched* indicator-timeframe OHLCV window (see
# `indicator_ktype`), regardless of the main chart's own `lookback_days`.
# A coarser timeframe needs a longer calendar span to accumulate enough
# bars for an indicator's own warmup -- e.g. RSI(14) needs 14 Daily bars,
# which a short `lookback_days` (reasonable for a 15-min main chart) would
# never reach, leaving RSI entirely NaN. 90 calendar days comfortably
# covers RSI(14)/MACD(26)'s warmup even on Daily bars.
_MIN_INDICATOR_LOOKBACK_DAYS = 90


class UnknownIndicatorError(ValueError):
    """Raised when the caller asks for an indicator id not in the catalog."""


class OhlcvTimeoutError(ValueError):
    """Raised when `get_ohlcv` doesn't return within `_OHLCV_TIMEOUT_SECONDS`
    -- distinct from a plain "no data for this symbol" `ValueError` so the
    API layer can return 504 instead of 404.
    """


def _fetch_corporate_actions(df, symbol: str) -> list | None:
    """Ex-dividend dates and splits inside the chart's own window."""
    from market_lab.data import coverage as cov
    from market_lab.data.moomoo_reference import corporate_actions

    if not cov.is_covered(cov.REFERENCE, symbol) or df.empty:
        return None

    from . import moomoo_routes
    from .shorts_routes import _gateway_code

    since = df.index[0].date().isoformat()
    return corporate_actions(moomoo_routes._quote(), _gateway_code(symbol), since=since) or None


def _attach_capital_flow(df, symbol: str) -> None:
    """Write the gateway's daily capital flow onto `df` as two columns.

    Aligned by calendar date rather than joined positionally: the flow series
    and the price series come from different endpoints and neither guarantees
    the other's trading calendar. A day the gateway has no flow for is left
    NaN, which the renderer draws as a gap -- better than carrying the
    previous day's figure forward and inventing institutional activity that
    did not happen.

    Silent for a market the dataset does not reach; the caller logs failures.
    """
    from market_lab.data import coverage as cov
    from market_lab.data.moomoo_positioning import capital_flow

    if not cov.is_covered(cov.CAPITAL_FLOW, symbol) or df.empty:
        return

    from . import moomoo_routes
    from .shorts_routes import _gateway_code

    start = df.index[0].date().isoformat()
    end = df.index[-1].date().isoformat()
    flow = capital_flow(
        moomoo_routes._quote(), _gateway_code(symbol),
        period="day", start=start, end=end,
    )
    if flow.empty:
        return

    dated = flow.copy()
    dated["_date"] = pd.to_datetime(dated["capital_flow_item_time"]).dt.normalize()
    dated = dated.drop_duplicates("_date").set_index("_date")

    index_dates = pd.DatetimeIndex(df.index).normalize()
    df["capital_flow_main"] = dated["main_in_flow"].reindex(index_dates).to_numpy()
    df["capital_flow_small"] = dated["sml_in_flow"].reindex(index_dates).to_numpy()


def build_chart(
    symbol: str,
    *,
    ktype: str = "daily",
    lookback_days: int = 380,
    indicator_ids: list[str] | None = None,
    indicator_ktype: str | None = None,
    session: str = "rth",
) -> go.Figure:
    """Fetch `symbol`'s OHLCV and return a Plotly figure with the requested
    indicators overlaid.

    Args:
        symbol: passed straight through to `data.router.get_ohlcv` (bare,
            `.AX`-suffixed, or Futu-qualified).
        ktype, lookback_days: see `data.router.get_ohlcv`.
        indicator_ids: ids from `indicators_catalog.INDICATORS`; unknown ids
            raise `UnknownIndicatorError` rather than being silently ignored.
        indicator_ktype: if given and it resolves to a different candle
            interval than `ktype`, the bottom sub-chart indicators that
            support it (RSI, MACD, Volume Delta, CVD -- see
            `_CROSS_TIMEFRAME_SUBCHART_IDS`; Volume itself always stays on
            the main chart's own bars) are computed on a *separately
            fetched* OHLCV series at this interval instead of the main
            chart's own bars, then forward-filled back onto the main
            chart's timestamps (e.g. a Daily RSI held flat across each
            day's 15-min bars, matching TradingView's "indicator on a
            higher timeframe" convention). `None`, empty, or the same
            interval as `ktype` means "compute on the main chart's own
            bars" (today's behavior, no extra fetch).

    Raises:
        UnknownIndicatorError: an id isn't in the catalog.
        ValueError: no data was returned for `symbol`.
    """
    indicator_ids = indicator_ids or []
    unknown = [i for i in indicator_ids if not is_known(i)]
    if unknown:
        raise UnknownIndicatorError(f"Unknown indicator id(s): {unknown}")

    df = _fetch_ohlcv_with_timeout(symbol, ktype, lookback_days, session)
    if df is None or df.empty:
        raise ValueError(f"No data returned for {symbol!r}")
    df.columns = [str(c).lower() for c in df.columns]

    wanted = set(indicator_ids)

    swings, events = [], []
    if wanted & _NEEDS_STRUCTURE:
        try:
            swings, events = analyze_structure(df, lookback=3)
        except Exception:
            logger.exception("structure analysis failed for %s", symbol)

    fvgs = []
    if wanted & _NEEDS_FVGS:
        try:
            fvgs = pd_array.find_fair_value_gaps(df, max_gaps_per_side=len(df))
        except Exception:
            logger.exception("fair_value_gap failed for %s", symbol)

    order_blocks = []
    if wanted & _NEEDS_ORDER_BLOCKS:
        try:
            order_blocks = pd_array.find_order_blocks(df, events)
        except Exception:
            logger.exception("order_blocks failed for %s", symbol)

    breakers = []
    if wanted & _NEEDS_BREAKERS:
        try:
            breakers = pd_array.find_breaker_blocks(order_blocks, df)
        except Exception:
            logger.exception("breaker_blocks failed for %s", symbol)

    zones: dict[str, list] = {}
    if "order_blocks" in wanted:
        zones["ob"] = order_blocks
    if "breaker_blocks" in wanted:
        zones["breaker"] = breakers
    if "mitigation_blocks" in wanted:
        try:
            zones["mitigation"] = pd_array.find_mitigation_blocks(df, events)
        except Exception:
            logger.exception("mitigation_blocks failed for %s", symbol)
    if "unicorn" in wanted:
        try:
            zones["unicorn"] = pd_array.find_unicorn_setups(breakers, fvgs)
        except Exception:
            logger.exception("unicorn failed for %s", symbol)
    if "ob_fvg_confluence" in wanted:
        try:
            zones["ob_fvg"] = pd_array.find_zone_confluence(order_blocks, fvgs, kind="ob_fvg")
        except Exception:
            logger.exception("ob_fvg_confluence failed for %s", symbol)
    if "ndog" in wanted:
        try:
            zones["ndog"] = pd_array.find_ndog(df)
        except Exception:
            logger.exception("ndog failed for %s", symbol)
    if "nwog" in wanted:
        try:
            zones["nwog"] = pd_array.find_nwog(df)
        except Exception:
            logger.exception("nwog failed for %s", symbol)
    if "volume_weighted_order_block" in wanted:
        try:
            zones["vwob"] = pd_array.find_volume_weighted_order_blocks(df)
        except Exception:
            logger.exception("volume_weighted_order_block failed for %s", symbol)

    bar_atr = None
    if wanted & _NEEDS_ATR:
        bar_atr = compute_atr(df)

    trade_levels = []
    levels_by_setup: dict[str, list] = {}
    for setup_id in wanted & _SETUP_LEVEL_IDS:
        try:
            levels = SETUP_REGISTRY[setup_id].detect_fn(df, bar_atr)
        except Exception:
            logger.exception("%s failed for %s", setup_id, symbol)
            continue
        trade_levels.extend(levels)
        levels_by_setup[setup_id] = levels

    corporate_actions = None
    if "corporate_actions" in wanted:
        try:
            corporate_actions = _fetch_corporate_actions(df, symbol)
        except Exception:
            logger.exception("corporate_actions failed for %s", symbol)

    volume_profile = None
    if "volume_profile" in wanted:
        try:
            volume_profile = compute_volume_profile(df)
        except Exception:
            logger.exception("volume_profile failed for %s", symbol)

    # BigBeluga's Session VWAP Profile & Candle Delta. The anchor comes from
    # the script's own auto table, which targets ~200 candles per period --
    # seven months on daily bars, so a year of data draws two profiles. That
    # is the script's behaviour, not a bug, and the catalog entry says so.
    vwap_band_profile = None
    if "vwap_band_profile" in wanted:
        try:
            vwap_band_profile = compute_vwap_band_profile(df)
        except Exception:
            logger.exception("vwap_band_profile failed for %s", symbol)

    dealing_range = None
    if "dealing_range" in wanted:
        try:
            dealing_range = pd_array.compute_dealing_range(swings)
        except Exception:
            logger.exception("dealing_range failed for %s", symbol)

    swing_strengths = []
    if "swing_strength" in wanted:
        try:
            swing_strengths = classify_swing_strength(df, swings, bar_atr)
        except Exception:
            logger.exception("swing_strength failed for %s", symbol)

    weekly_high_low = None
    if "weekly_high_low" in wanted:
        try:
            weekly_high_low = compute_previous_week_high_low(df)
        except Exception:
            logger.exception("weekly_high_low failed for %s", symbol)

    trend_matrix = None
    if "ms_trend_matrix" in wanted:
        try:
            trend_matrix = compute_trend_matrix(df)
        except Exception:
            logger.exception("ms_trend_matrix failed for %s", symbol)

    # Price overlays -- SMA/EMA presets, VWAP+bands, Bollinger Bands all
    # write straight onto `df` as columns (same convention as rsi/macd
    # above); `core.plotly_charts._add_price_overlays` picks up whichever
    # of those column names are present, so no result object needs passing
    # through `build_interactive_chart` for any of these three.
    for period in _SMA_EMA_PERIODS:
        sma_id = f"sma{period}"
        if sma_id in wanted:
            try:
                df[sma_id] = sma(df["close"], period)
            except Exception:
                logger.exception("%s failed for %s", sma_id, symbol)
        ema_id = f"ema{period}"
        if ema_id in wanted:
            try:
                # `ema` (ewm(adjust=False)) emits a value from the very first
                # bar, so a 180-period EMA over 60 bars would still draw --
                # as a near-flat line pinned close to the first bar's close,
                # nowhere near a real 180-period average. `sma`'s own
                # `min_periods=window` already suppresses that case, so the
                # same warmup is applied here to keep both families honest
                # (and consistent: otherwise ema180 draws where sma180
                # silently doesn't).
                df[ema_id] = ema(df["close"], period).where(
                    df["close"].notna().cumsum() >= period
                )
            except Exception:
                logger.exception("%s failed for %s", ema_id, symbol)

    if "vwap" in wanted:
        try:
            bands = vwap_bands(
                df["high"], df["low"], df["close"], df["volume"],
                reset_period=_vwap_reset_period(df.index),
            )
            df["vwap"] = bands["vwap"]
            df["vwap_upper"] = bands["upper"]
            df["vwap_lower"] = bands["lower"]
        except Exception:
            logger.exception("vwap failed for %s", symbol)

    if "bollinger_bands" in wanted:
        try:
            bb = bollinger_bands(df["close"])
            df["bb_mid"] = bb["mid"]
            df["bb_upper"] = bb["upper"]
            df["bb_lower"] = bb["lower"]
        except Exception:
            logger.exception("bollinger_bands failed for %s", symbol)

    trend_projection = None
    if "trend_projection" in wanted:
        try:
            trend_projection = linear_trend_projection(df)
        except Exception:
            logger.exception("trend_projection failed for %s", symbol)

    swing_trendlines = []
    if "trendlines_swing" in wanted:
        try:
            swing_trendlines = find_swing_trendlines(df)
        except Exception:
            logger.exception("trendlines_swing failed for %s", symbol)

    wave_count = None
    if "wave_count" in wanted:
        try:
            # Best fit only -- Elliott counts are ambiguous by nature, so the
            # chart shows one and puts its score in the legend rather than
            # implying more certainty by drawing several.
            # `bars` is what makes truncation reachable (Lesson 12): the
            # sub-count inside wave 5 needs the frame, and without it a
            # truncated fifth is rejected as it was before.
            found = find_wave_counts(swings, bars=df)
            wave_count = found[0] if found else None
        except Exception:
            logger.exception("wave_count failed for %s", symbol)

    sr_levels = []
    if "sr_map" in wanted:
        try:
            sr_levels = build_sr_map(_sr_map_frames(symbol, ktype, lookback_days, df))
        except Exception:
            logger.exception("sr_map failed for %s", symbol)

    volume_nodes = []
    if "volume_nodes" in wanted or "key_level_stacks" in wanted:
        try:
            # NODE_BINS, not the histogram's 24: a valley cannot resolve
            # inside a bin a tenth of the range wide. See core/volume_nodes.py.
            node_profile = compute_volume_profile(df, num_bins=NODE_BINS)
            if node_profile is not None:
                volume_nodes = find_volume_nodes(node_profile)
        except Exception:
            logger.exception("volume_nodes failed for %s", symbol)

    key_level_clusters = []
    if "key_level_stacks" in wanted:
        try:
            key_level_clusters = _key_level_clusters(df, swings, events, bar_atr)
        except Exception:
            logger.exception("key_level_stacks failed for %s", symbol)

    wave_entry_zones = []
    if "wave_entries" in wanted:
        try:
            from market_lab.core.wave_entries import find_wave_entries, live_entries

            # Only what is still in play: an invalidated zone is a level the
            # rules already discarded, and drawing them all is the "counts
            # requiring constant relabeling" the lesson warns against.
            wave_entry_zones = live_entries(find_wave_entries(df, swings))
        except Exception:
            logger.exception("wave_entries failed for %s", symbol)

    opening_ranges, opening_range_breaks = [], []
    if "opening_range" in wanted:
        try:
            from market_lab.core.opening_range import (
                find_opening_range_breaks,
                find_opening_ranges,
            )

            # Both return [] on a daily frame, where a "first 30 minutes" is
            # the whole session -- so no guard on ktype is needed here.
            opening_ranges = find_opening_ranges(df, atr=bar_atr)
            opening_range_breaks = find_opening_range_breaks(df, atr=bar_atr)
        except Exception:
            logger.exception("opening_range failed for %s", symbol)

    channel = None
    if "channel" in wanted:
        try:
            from market_lab.core.channels import find_channel

            channel = find_channel(df, swings=swings)
        except Exception:
            logger.exception("channel failed for %s", symbol)

    liquidity_levels = []
    if "resting_liquidity" in wanted:
        try:
            liquidity_levels = find_liquidity_levels(df, swings)
        except Exception:
            logger.exception("resting_liquidity failed for %s", symbol)

    trades: list[TradeMarker] = []
    if "portfolio_trades" in wanted:
        try:
            rows = _list_trades(symbol)
            if not rows.empty:
                # Only what falls inside the loaded window -- a marker snapped
                # to the nearest bar would otherwise pile up on the first or
                # last candle for every trade outside it.
                dates = pd.to_datetime(rows["trade_date"])
                # Bars are tz-aware (the exchange's timezone), trade dates are
                # not, and pandas refuses to compare the two -- so bound the
                # window on a naive copy of the index.
                index = pd.DatetimeIndex(df.index)
                naive = index.tz_localize(None) if index.tz is not None else index
                first, last = naive[0].normalize(), naive[-1].normalize()
                visible = rows[(dates >= first) & (dates <= last)]
                trades = [
                    TradeMarker(
                        date=pd.Timestamp(r["trade_date"]),
                        side=str(r["side"]).upper(),
                        shares=float(r["shares"]),
                        price=float(r["price"]),
                    )
                    for _, r in visible.iterrows()
                ]
        except Exception:
            logger.exception("portfolio_trades failed for %s", symbol)

    candlestick_patterns = []
    wanted_patterns = wanted & _PATTERN_IDS.keys()
    if wanted_patterns:
        try:
            # One detection pass finds every pattern, so run it once and
            # filter -- never once per selected pattern.
            detector = CandlestickPatternDetector(df.rename(columns=str.capitalize))
            selected = {_PATTERN_IDS[i] for i in wanted_patterns}
            candlestick_patterns = [
                p for p in detector.detect_all_patterns() if p.pattern_name in selected
            ]
        except Exception:
            logger.exception("candlestick patterns failed for %s", symbol)

    # LuxAlgo "Smart Money Concepts" -- internal (leg size 5) and swing
    # (leg size 50) each get their own independent pivot/structure/order-
    # block computation; strong/weak and premium/discount additionally
    # need the swing pivots+events for their shared trailing-extremes state.
    smc_internal_events, smc_internal_blocks = [], []
    if wanted & _NEEDS_SMC_INTERNAL:
        try:
            internal_pivots = smc_find_leg_pivots(df, size=_SMC_INTERNAL_LEG_SIZE)
            smc_internal_events = smc_detect_structure_events(df, internal_pivots)
            if "smc_internal_order_blocks" in wanted:
                smc_internal_blocks = smc_find_order_blocks(
                    df, smc_internal_events, atr_length=_SMC_ATR_LENGTH,
                )
        except Exception:
            logger.exception("smc internal structure/order blocks failed for %s", symbol)

    smc_swing_pivots, smc_swing_events, smc_swing_blocks = [], [], []
    if wanted & _NEEDS_SMC_SWING:
        try:
            smc_swing_pivots = smc_find_leg_pivots(df, size=_SMC_SWING_LEG_SIZE)
            smc_swing_events = smc_detect_structure_events(df, smc_swing_pivots)
            if "smc_swing_order_blocks" in wanted:
                smc_swing_blocks = smc_find_order_blocks(df, smc_swing_events, atr_length=_SMC_ATR_LENGTH)
        except Exception:
            logger.exception("smc swing structure/order blocks failed for %s", symbol)

    smc_equal_hl = []
    if "smc_equal_highs_lows" in wanted:
        try:
            smc_equal_hl = smc_find_equal_highs_lows(
                df, size=_SMC_EQUAL_HL_SIZE, threshold=_SMC_EQUAL_HL_THRESHOLD, atr_length=_SMC_ATR_LENGTH,
            )
        except Exception:
            logger.exception("smc_equal_highs_lows failed for %s", symbol)

    smc_fvgs = []
    if "smc_fair_value_gaps" in wanted:
        try:
            smc_fvgs = smc_find_fair_value_gaps(df)
        except Exception:
            logger.exception("smc_fair_value_gaps failed for %s", symbol)

    smc_mtf_levels = {}
    if "smc_mtf_levels" in wanted:
        try:
            # Only periods strictly coarser than the chart's own bars. On a
            # daily chart the "prior day high" is just the previous bar's
            # high, and labelling it PDH implies a higher-timeframe reference
            # that is not there.
            for period in coarser_periods(df):
                level = smc_compute_prior_period_high_low(df, period)
                if level is not None:
                    smc_mtf_levels[period] = level
        except Exception:
            logger.exception("smc_mtf_levels failed for %s", symbol)

    smc_strong_weak = None
    if "smc_strong_weak" in wanted:
        try:
            smc_strong_weak = smc_compute_strong_weak_high_low(df, smc_swing_pivots, smc_swing_events)
        except Exception:
            logger.exception("smc_strong_weak failed for %s", symbol)

    smc_premium_discount_zones = None
    if "smc_premium_discount" in wanted:
        try:
            smc_premium_discount_zones = smc_compute_premium_discount_zones(df, smc_swing_pivots)
        except Exception:
            logger.exception("smc_premium_discount failed for %s", symbol)

    structural_protection = []
    if "structural_swing_quality" in wanted:
        try:
            structural_protection = classify_structural_protection(swings, events)
        except Exception:
            logger.exception("structural_swing_quality failed for %s", symbol)

    swing_failure_patterns = []
    if "swing_failure_pattern" in wanted:
        try:
            swing_failure_patterns = find_swing_failure_patterns(df, swings)
        except Exception:
            logger.exception("swing_failure_pattern failed for %s", symbol)

    divergences: dict[str, list] = {}
    for osc in _DIVERGENCE_OSCILLATORS:
        if f"{osc}_divergence" not in wanted:
            continue
        try:
            series = oscillator_series(df, osc)
            if series is not None:
                divergences[osc] = find_divergences(df, series, name=osc, swings=swings)
        except Exception:
            logger.exception("%s_divergence failed for %s", osc, symbol)

    sfp_liquidity_combos = []
    if "sfp_liquidity_combo" in wanted:
        try:
            # Order blocks and FVGs only feed the conviction tier, so a
            # missing one costs a label, never the combos themselves.
            sfp_liquidity_combos = find_sfp_liquidity_combos(
                df, swings, zones=list(order_blocks) + list(fvgs)
            )
        except Exception:
            logger.exception("sfp_liquidity_combo failed for %s", symbol)

    # Entry-style markers (Lesson 3: aggressive-touch vs conservative-
    # confirmed entry) over whichever Order Block / Breaker Block zones are
    # already computed, regardless of whether those ids were separately
    # selected -- same "dependency computed internally" convention as
    # breaker_blocks/unicorn.
    entry_markers: list[tuple] = []
    if "entry_zones" in wanted:
        for zone in order_blocks + breakers:
            try:
                entry_markers.append((zone, pd_array.zone_entry_prices(df, zone)))
            except Exception:
                logger.exception("entry_zones failed for %s (%s)", symbol, zone.kind)

    # Embedded Volume Profile: one per Volume Accumulation/Rejection level,
    # computed over that level's own rotation/rejection window
    # (window_start/window_end) -- an order-block-style setup's internal
    # volume distribution, not the whole-chart profile above.
    embedded_volume_profiles: list[tuple] = []
    for setup_id in wanted & _EMBEDDED_PROFILE_SETUP_IDS:
        for level in levels_by_setup.get(setup_id, []):
            if level.window_start is None or level.window_end is None:
                continue
            try:
                window_df = df.loc[level.window_start:level.window_end]
                window_profile = compute_volume_profile(window_df)
                if window_profile is not None:
                    embedded_volume_profiles.append((window_profile, level.window_start, level.window_end))
            except Exception:
                logger.exception("embedded volume profile failed for %s (%s)", symbol, setup_id)

    # Bottom sub-chart panels: compute each requested one's backing
    # column(s) onto `df` and only keep the id if that succeeds -- same
    # "one bad indicator doesn't kill the request" convention as every
    # other detector above, plus this keeps `subcharts` (passed to
    # `build_interactive_chart`) in sync with what's actually on `df`.
    subcharts: list[str] = []
    cross_timeframe = False

    if "volume" in wanted:
        subcharts.append("volume")

    # Fetched per symbol rather than derived from the bars, so it writes its
    # own columns and is appended only if they landed -- a market the dataset
    # does not reach leaves no panel rather than an empty one. Deliberately
    # outside the `indicator_df` block below: the gateway's flow series is
    # daily, so it cannot honour `indicator_ktype`, which is also why it is
    # absent from `_CROSS_TIMEFRAME_SUBCHART_IDS`.
    if "capital_flow" in wanted:
        try:
            _attach_capital_flow(df, symbol)
            if "capital_flow_main" in df.columns:
                subcharts.append("capital_flow")
        except Exception:
            logger.exception("capital_flow failed for %s", symbol)

    subchart_wanted = wanted & _CROSS_TIMEFRAME_SUBCHART_IDS
    if subchart_wanted:
        indicator_df = df
        if indicator_ktype and resolve_ktype(indicator_ktype) != resolve_ktype(ktype):
            try:
                alt_lookback_days = max(lookback_days, _MIN_INDICATOR_LOOKBACK_DAYS)
                alt_df = _fetch_ohlcv_with_timeout(symbol, indicator_ktype, alt_lookback_days)
                if alt_df is not None and not alt_df.empty:
                    alt_df.columns = [str(c).lower() for c in alt_df.columns]
                    indicator_df = alt_df
                    cross_timeframe = True
            except Exception:
                logger.exception(
                    "failed to fetch indicator_ktype=%r for %s -- computing sub-charts on the "
                    "main chart's own %r bars instead",
                    indicator_ktype, symbol, ktype,
                )

        def _onto_main_chart(series):
            # Forward-fill the alt-timeframe value onto the main chart's
            # own bars (e.g. a Daily RSI held flat across a day's worth of
            # 15-min bars) -- a no-op when computed on the main df already.
            return series.reindex(df.index, method="ffill") if cross_timeframe else series

        if "rsi" in wanted:
            try:
                df["rsi14"] = _onto_main_chart(rsi(indicator_df["close"]))
                subcharts.append("rsi")
            except Exception:
                logger.exception("rsi failed for %s", symbol)

        if "macd" in wanted:
            try:
                macd_df = macd(indicator_df["close"])
                df["macd"] = _onto_main_chart(macd_df["macd"])
                df["macd_signal"] = _onto_main_chart(macd_df["signal"])
                df["macd_hist"] = _onto_main_chart(macd_df["histogram"])
                subcharts.append("macd")
            except Exception:
                logger.exception("macd failed for %s", symbol)

        delta = None
        if wanted & {"volume_delta", "cvd"}:
            try:
                delta = volume_delta(
                    volume=indicator_df["volume"], close=indicator_df["close"],
                    high=indicator_df["high"], low=indicator_df["low"],
                )
                if "volume_delta" in wanted:
                    df["volume_delta"] = _onto_main_chart(delta)
                    subcharts.append("volume_delta")
            except Exception:
                logger.exception("volume_delta failed for %s", symbol)
                delta = None

        if "cvd" in wanted and delta is not None:
            try:
                # A plain running total over the whole visible window --
                # no periodic reset. anchor=None means cumulative_volume_delta
                # never resets the accumulation, regardless of timeframe.
                df["cvd"] = _onto_main_chart(cumulative_volume_delta(delta, anchor=None))
                subcharts.append("cvd")
            except Exception:
                logger.exception("cvd failed for %s", symbol)

    if "nwo" in wanted:
        try:
            from market_lab.core.neural_weight_oscillator import compute_nwo

            # Training OFF for the chart. With it on, the oscillator's value on
            # a given date depends on how much history was fetched, so the same
            # bar would move whenever the lookback changed. See the module
            # docstring in core/neural_weight_oscillator.py.
            nwo = compute_nwo(indicator_df, use_training=False)
            if nwo is not None:
                df["nwo"] = _onto_main_chart(nwo.oscillator)
                df["nwo_signal"] = _onto_main_chart(nwo.signal_line)
                df["nwo_hist"] = _onto_main_chart(nwo.histogram)
                df["nwo_bull"] = _onto_main_chart(nwo.bull_signal.astype(float)).fillna(0).astype(bool)
                df["nwo_bear"] = _onto_main_chart(nwo.bear_signal.astype(float)).fillna(0).astype(bool)
                subcharts.append("nwo")
        except Exception:
            logger.exception("nwo failed for %s", symbol)

    subcharts.sort(key=_SUBCHART_ORDER.index)

    # swings is also needed (not just for the base "structure" toggle)
    # whenever structural_swing_quality is selected -- that renderer labels
    # points from `swings`, structural_protection only carries the labels.
    fig = build_interactive_chart(
        symbol,
        df,
        swings=swings if wanted & {"structure", "structural_swing_quality"} else None,
        events=events if "structure" in wanted else None,
        fvgs=fvgs if "fair_value_gap" in wanted else None,
        zones=zones or None,
        trade_levels=trade_levels or None,
        volume_profile=volume_profile,
        vwap_band_profile=vwap_band_profile,
        corporate_actions=corporate_actions,
        dealing_range=dealing_range,
        swing_strengths=swing_strengths or None,
        structural_protection=structural_protection or None,
        swing_failure_patterns=swing_failure_patterns or None,
        sfp_liquidity_combos=sfp_liquidity_combos or None,
        divergences=divergences or None,
        entry_markers=entry_markers or None,
        weekly_high_low=weekly_high_low,
        trend_matrix=trend_matrix,
        trend_projection=trend_projection,
        swing_trendlines=swing_trendlines or None,
        candlestick_patterns=candlestick_patterns or None,
        trades=trades or None,
        liquidity_levels=liquidity_levels or None,
        sr_levels=sr_levels or None,
        # Only when the reader asked for them: the nodes are also computed as
        # an input to key_level_stacks, and a dependency must not draw itself.
        volume_nodes=(volume_nodes if "volume_nodes" in wanted else None) or None,
        key_level_clusters=key_level_clusters or None,
        wave_entries=wave_entry_zones or None,
        opening_ranges=opening_ranges or None,
        opening_range_breaks=opening_range_breaks or None,
        channel=channel,
        wave_count=wave_count,
        smc_internal_structure=smc_internal_events if "smc_internal_structure" in wanted else None,
        smc_swing_structure=smc_swing_events if "smc_swing_structure" in wanted else None,
        smc_internal_order_blocks=smc_internal_blocks or None,
        smc_swing_order_blocks=smc_swing_blocks or None,
        smc_equal_highs_lows=smc_equal_hl or None,
        smc_fair_value_gaps=smc_fvgs or None,
        smc_mtf_levels=smc_mtf_levels or None,
        smc_strong_weak=smc_strong_weak,
        smc_premium_discount_zones=smc_premium_discount_zones,
        embedded_volume_profiles=embedded_volume_profiles or None,
        # Explicit list, never collapsed to `None` -- this caller always
        # knows exactly which sub-charts (if any) were requested, including
        # the "none at all, not even Volume" case (an empty list); `None`
        # specifically means "old caller, apply the Volume-only default"
        # (see `build_interactive_chart`'s docstring), which doesn't apply
        # here.
        subcharts=subcharts,
        subcharts_stepped=cross_timeframe,
        title=(
            f"{symbol} — {ktype}"
            + (" · extended hours 04:05–20:00" if session != "rth" else "")
        ),
    )

    # Plotly keeps the viewer's pan/zoom across a re-render only while
    # `uirevision` is unchanged. Without it, an auto-refreshing card would
    # snap back to the default view every time new bars arrived -- twelve
    # times an hour on a 5min chart. Keyed on what the chart *is*, not on its
    # data: new bars keep the view, while switching symbol or timeframe is a
    # different chart and correctly resets it.
    fig.update_layout(uirevision=f"{symbol}:{ktype}")
    return fig

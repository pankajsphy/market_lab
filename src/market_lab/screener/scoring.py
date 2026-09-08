"""The screener's rule-based, long-biased "win score" (0-100).

This is a **heuristic composite score, not a statistically validated
probability** -- it combines signals from market_lab's existing,
already-tested market-analysis library rather than detecting anything
itself. An explicit phase 2 (not built here) would replace or augment this
with a trained classifier's actual predict_proba output; until then, treat
the number as "how many bullish things line up right now," not "P(win)."

Components (see ScoreWeights for the exact point allocation):
  - Trend bias: core.structure.analyze_structure/current_bias
  - Active long-setup confluence: scanning.scanner.run_setups (volume_
    accumulation/trend/rejection) + strategies.vp_playbook.setups.
    fair_value_gap.detect, filtered to direction == "long" and still
    untouched -- "more confirmations, the better", the same idea
    setups.price_action.add_confluences already documents.
  - Volume Profile position: core.volume_profile.compute_volume_profile +
    scanning.profile_shapes.classify_profile_shape.
  - RSI momentum band: core.indicators.rsi.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import rsi as compute_rsi
from market_lab.core.structure import analyze_structure, current_bias, find_swings
from market_lab.core.volume_profile import compute_volume_profile
from market_lab.scanning.profile_shapes import classify_profile_shape
from market_lab.scanning.scanner import DEFAULT_SETUPS, run_setups
from market_lab.strategies.vp_playbook.setups import fair_value_gap
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


@dataclass
class ScoreWeights:
    """Points on offer per component; the five cap out at 110 total.

    Divergence was added last and its 10 points sit *on top* of the original
    100 rather than being carved out of the other four. Rescaling them would
    silently change every score already stored in `screener.db`, making a
    new run incomparable with an old one for reasons that have nothing to do
    with the market. Tune freely -- nothing downstream depends on these
    specific numbers.
    """

    trend_uptrend: float = 30.0
    trend_ranging: float = 10.0
    trend_downtrend: float = 0.0

    confluence_per_setup: float = 15.0
    confluence_max: float = 40.0
    confluence_proximity_atr_mult: float = 3.0  # "near" = within this many ATRs of current price

    value_area_inside: float = 20.0
    value_area_below: float = 10.0  # a discount to POC/value -- a *pullback* opportunity for long
    value_area_above: float = 0.0   # extended above accepted value -- weakest long entry

    # Scaled by how many of the six oscillators agree, because a lone
    # divergence is the modal case: 38% of them on this watchlist show on one
    # oscillator only. Full marks needs `divergence_full_agreement` of them.
    divergence_max: float = 10.0
    divergence_full_agreement: int = 4

    rsi_max: float = 10.0
    rsi_sweet_low: float = 40.0
    rsi_sweet_high: float = 65.0


@dataclass
class ScoreBreakdown:
    trend_bias: str | None
    trend_points: float
    active_long_levels: list[TradeLevel]
    confluence_points: float
    profile_shape: str
    value_area_position: str | None
    value_area_points: float
    rsi: float | None
    rsi_points: float
    divergence: str | None
    divergence_points: float
    total: float


def _score_trend(df: pd.DataFrame, weights: ScoreWeights) -> tuple[str | None, float]:
    _, events = analyze_structure(df, lookback=3)
    bias = current_bias(events)
    if bias == "up":
        return bias, weights.trend_uptrend
    if bias == "down":
        return bias, weights.trend_downtrend
    return bias, weights.trend_ranging


def _active_long_levels(df: pd.DataFrame, atr: pd.Series, weights: ScoreWeights) -> list[TradeLevel]:
    """Untouched long-direction levels from the core setups + Fair Value Gap,
    within `confluence_proximity_atr_mult` ATRs of the current close --
    mirrors scanning.scanner.scan's own untouched-level check, applied here
    to a combined core-setups + FVG level list (scanner.scan doesn't include
    FVG, matching the codebase's existing "FVG is a confirmation input, not
    a core setup" convention -- see setups/fair_value_gap.py's docstring).
    """
    positions = {date: i for i, date in enumerate(df.index)}
    last_close = float(df["close"].iloc[-1])
    last_atr = atr.iloc[-1]
    proximity = weights.confluence_proximity_atr_mult * last_atr if pd.notna(last_atr) and last_atr > 0 else float("inf")

    levels = run_setups(df, atr, setups=DEFAULT_SETUPS) + fair_value_gap.detect(df, atr)
    active_long = []
    for level in levels:
        if level.direction != "long":
            continue
        start = positions.get(level.timestamp)
        if start is None:
            continue
        touched = any(df["low"].iloc[j] <= level.price <= df["high"].iloc[j] for j in range(start + 1, len(df)))
        if touched:
            continue
        if abs(last_close - level.price) > proximity:
            continue
        active_long.append(level)

    return active_long


def _score_confluence(active_long_levels: list[TradeLevel], weights: ScoreWeights) -> float:
    return min(weights.confluence_max, len(active_long_levels) * weights.confluence_per_setup)


def _score_value_area(df: pd.DataFrame, weights: ScoreWeights) -> tuple[str, str | None, float]:
    profile = compute_volume_profile(df)
    if profile is None:
        return "n/a", None, 0.0

    shape = classify_profile_shape(profile).shape
    last_close = float(df["close"].iloc[-1])
    if last_close > profile.vah:
        position = "above value area"
        points = weights.value_area_above
    elif last_close < profile.val:
        position = "below value area"
        points = weights.value_area_below
    else:
        position = "inside value area"
        points = weights.value_area_inside

    return shape, position, points


def _score_rsi(df: pd.DataFrame, weights: ScoreWeights) -> tuple[float | None, float]:
    rsi_series = compute_rsi(df["close"])
    rsi_value = rsi_series.iloc[-1] if not rsi_series.empty else None
    if rsi_value is None or pd.isna(rsi_value):
        return None, 0.0

    if weights.rsi_sweet_low <= rsi_value <= weights.rsi_sweet_high:
        return float(rsi_value), weights.rsi_max
    # Linear taper outside the sweet band, floor at 0.
    if rsi_value < weights.rsi_sweet_low:
        frac = max(0.0, rsi_value / weights.rsi_sweet_low)
    else:
        frac = max(0.0, (100.0 - rsi_value) / (100.0 - weights.rsi_sweet_high))
    return float(rsi_value), round(weights.rsi_max * frac, 2)


def _score_divergence(df: pd.DataFrame, weights: ScoreWeights) -> tuple[str | None, float]:
    """The strongest recent bullish divergence, scored by agreement.

    Long-bias like the rest of this module, so only bullish shapes earn
    points -- regular bullish (a reversal up) and hidden bullish (a
    continuation up) both qualify, and bearish ones score nothing rather than
    going negative, matching how `value_area_above` treats a weak long.

    Scaled by agreement rather than presence. Every ticker on this watchlist
    has a divergence somewhere, so presence separates nothing; how many of
    the six oscillators say the same thing does.
    """
    from market_lab.core.divergence import (
        OSCILLATORS,
        cluster_divergences,
        find_divergences,
        oscillator_series,
    )

    try:
        swings = find_swings(df, lookback=3)
        found = []
        for name in OSCILLATORS:
            series = oscillator_series(df, name)
            if series is not None:
                found += find_divergences(df, series, name=name, swings=swings)
        clusters = [
            c for c in cluster_divergences(found)
            if c.direction == "bullish" and c.bars_since <= 30
        ]
    except Exception:
        return None, 0.0

    if not clusters:
        return None, 0.0

    best = max(clusters, key=lambda c: c.agreement)
    frac = min(1.0, best.agreement / max(1, weights.divergence_full_agreement))
    label = f"{best.kind} bullish ({best.agreement}/6)"
    return label, round(weights.divergence_max * frac, 2)


def score_ticker(df: pd.DataFrame, weights: ScoreWeights = ScoreWeights()) -> ScoreBreakdown:
    """Compute the long-bias win score for one ticker's OHLCV history.

    Args:
        df: OHLCV DataFrame (open/high/low/close/volume columns, DatetimeIndex),
            at least ~1 year of daily bars recommended for stable swing/
            volume-profile/RSI reads.
        weights: point allocation per component; defaults to ScoreWeights().

    Returns:
        ScoreBreakdown with the total score and every component's
        contribution, for the UI's per-ticker detail view.
    """
    atr = compute_atr(df, window=min(14, max(2, len(df) // 5)))

    trend_bias_value, trend_points = _score_trend(df, weights)
    active_long_levels = _active_long_levels(df, atr, weights)
    confluence_points = _score_confluence(active_long_levels, weights)
    shape, va_position, va_points = _score_value_area(df, weights)
    rsi_value, rsi_points = _score_rsi(df, weights)
    divergence_label, divergence_points = _score_divergence(df, weights)

    total = trend_points + confluence_points + va_points + rsi_points + divergence_points

    return ScoreBreakdown(
        trend_bias=trend_bias_value,
        trend_points=trend_points,
        active_long_levels=active_long_levels,
        confluence_points=confluence_points,
        profile_shape=shape,
        value_area_position=va_position,
        value_area_points=va_points,
        rsi=rsi_value,
        rsi_points=rsi_points,
        divergence=divergence_label,
        divergence_points=divergence_points,
        total=round(total, 2),
    )

"""Value Area edge fade: in a balanced, rotating market, fade the edges of the
Value Area back toward the POC.

The whole trade depends on the market actually being in rotation, so the
profile's *shape* is the gate: `scanning.profile_shapes.classify_profile_shape`
labels a balanced window "D", and only those windows produce levels. A "P" or
"b" window is a one-way move with a thick node at one end, and a "thin" one is
a trend that barely revisited any price -- fading either is fading a trend.

Each qualifying window yields two levels, VAL (long) and VAH (short), both
timestamped at the window's last bar: the profile is only computable once that
bar closed, so nothing here is known before the backtester may act on it.
"""

from __future__ import annotations

import pandas as pd

from market_lab.scanning.profile_shapes import classify_profile_shape, profile_over_window
from market_lab.strategies.trade_level import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    window_bars: int = 20,
    step_bars: int = 5,
    num_bins: int = 24,
    value_area_pct: float = 0.70,
    shapes: tuple[str, ...] = ("D",),
    min_va_width_atr_mult: float = 0.0,
) -> list[TradeLevel]:
    """Detect Value Area edge fades.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        window_bars: how many bars each rolling profile covers.
        step_bars: how far the window advances between profiles. Stepping
            rather than sliding one bar at a time keeps near-identical
            overlapping windows from each contributing their own near-identical
            pair of levels, which would inflate the sample without adding
            evidence.
        num_bins/value_area_pct: passed to the window's profile.
        shapes: profile shapes to trade. Defaults to balanced ("D") only --
            see the module docstring for why the shape gate is the setup.
        min_va_width_atr_mult: skip windows whose Value Area is narrower than
            this multiple of ATR, where the two edges are barely distinct.

    Returns:
        Two TradeLevels (VAL long, VAH short) per qualifying window,
        timestamped at that window's last bar.
    """
    if len(df) < window_bars:
        return []

    levels: list[TradeLevel] = []
    for end_i in range(window_bars - 1, len(df), max(step_bars, 1)):
        start_i = end_i - window_bars + 1
        profile = profile_over_window(
            df, df.index[start_i], df.index[end_i], num_bins=num_bins, value_area_pct=value_area_pct
        )
        if profile is None:
            continue

        shape = classify_profile_shape(profile)
        if shape.shape not in shapes:
            continue

        bar_atr = atr.iloc[end_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        if (profile.vah - profile.val) < min_va_width_atr_mult * bar_atr:
            continue

        shared = {
            "shape": shape.shape,
            "poc": profile.poc_price,
            "val": profile.val,
            "vah": profile.vah,
            "poc_position": shape.poc_position,
            "va_width_atr": (profile.vah - profile.val) / bar_atr,
        }
        for price, direction in ((profile.val, "long"), (profile.vah, "short")):
            levels.append(
                TradeLevel(
                    timestamp=df.index[end_i],
                    price=float(price),
                    direction=direction,
                    setup_kind="value_area_edge_fade",
                    window_start=df.index[start_i],
                    window_end=df.index[end_i],
                    metadata=dict(shared),
                )
            )

    return levels

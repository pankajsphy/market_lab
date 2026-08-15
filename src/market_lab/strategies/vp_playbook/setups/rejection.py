"""Volume Setup #3: Rejection.

Finds a strong price rejection (`structure_ext.classify_swing_strength`'s
"strong" label: an aggressive wick plus a fast move away, not any
particular candle pattern -- matching the book's own "I don't care what
candle pattern there is" framing), computes a Volume Profile over the bars
spanning that rejection (from just before the pivot through the bar where
the reversal actually confirmed), and trades a return to that sub-window's
POC in the direction away from the rejected extreme: reject a low -> long,
reject a high -> short.
"""

from __future__ import annotations

import pandas as pd
from market_lab.core.structure import find_swings

from market_lab.scanning.profile_shapes import profile_over_window
from market_lab.scanning.structure_ext import classify_swing_strength
from .base import TradeLevel

_TYPE_TO_DIRECTION = {"L": "long", "H": "short"}


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    window_bars_before: int = 2,
    num_bins: int = 24,
    value_area_pct: float = 0.70,
    **strength_kwargs,
) -> list[TradeLevel]:
    """Detect Rejection setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `structure.find_swings`.
        window_bars_before: bars before the pivot included in the
            rejection's profile window (the window's end is the bar where
            the reversal actually confirmed, i.e.
            `pivot_index + reversal_bars` -- not a fixed count -- so the
            profile always covers the full push-and-reject move).
        num_bins/value_area_pct: passed to the sub-window's
            `compute_volume_profile` call.
        **strength_kwargs: forwarded to `classify_swing_strength` (e.g.
            `min_wick_ratio`, `reversal_atr_mult`).

    Returns:
        One TradeLevel per swing classified "strong", priced at the
        rejection window's Volume Profile POC, timestamped at the bar
        where the reversal confirmed (not the pivot bar itself -- a
        setup only becomes tradeable once it's known to be strong).
    """
    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    strengths = classify_swing_strength(df, swings, atr, **strength_kwargs)
    positions = {date: i for i, date in enumerate(df.index)}
    last_index = len(df) - 1

    levels: list[TradeLevel] = []
    for result in strengths:
        if result.label != "strong":
            continue

        swing = result.swing
        i = positions[swing.date]
        confirm_i = min(i + result.reversal_bars, last_index)
        window_start = df.index[max(0, i - window_bars_before)]
        window_end = df.index[confirm_i]

        profile = profile_over_window(df, window_start, window_end, num_bins=num_bins, value_area_pct=value_area_pct)
        if profile is None:
            continue

        levels.append(
            TradeLevel(
                timestamp=window_end,
                price=profile.poc_price,
                direction=_TYPE_TO_DIRECTION[swing.type],
                setup_kind="rejection",
                window_start=window_start,
                window_end=window_end,
                metadata={
                    "swing_price": swing.price,
                    "wick_ratio": result.wick_ratio,
                    "reversal_bars": result.reversal_bars,
                    "poc_volume": profile.poc_volume,
                    "value_area_low": profile.val,
                    "value_area_high": profile.vah,
                },
            )
        )

    return levels

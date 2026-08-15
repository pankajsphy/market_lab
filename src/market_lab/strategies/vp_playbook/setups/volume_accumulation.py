"""Volume Setup #1: Volume Accumulation.

Big institutions can only build a large position unnoticed during a
sideways rotation; once fully positioned, they push price aggressively in
that position's direction. This finds that rotation-then-breakout shape
(`consolidation.find_consolidation_breakouts`), computes a Volume Profile
over just the rotation window (`profile_shapes.profile_over_window`), and
trades a return to that sub-window's POC -- the price level where the
rotation's volume was heaviest -- in the breakout's direction.
"""

from __future__ import annotations

import pandas as pd

from market_lab.scanning.consolidation import find_consolidation_breakouts
from market_lab.scanning.profile_shapes import profile_over_window
from .base import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_bars: int = 5,
    max_range_atr_mult: float = 1.5,
    breakout_atr_mult: float = 1.0,
    num_bins: int = 24,
    value_area_pct: float = 0.70,
) -> list[TradeLevel]:
    """Detect Volume Accumulation setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_bars/max_range_atr_mult/breakout_atr_mult: passed straight to
            `find_consolidation_breakouts`.
        num_bins/value_area_pct: passed to the sub-window's
            `compute_volume_profile` call.

    Returns:
        One TradeLevel per detected rotation+breakout, priced at the
        rotation's Volume Profile POC, in the breakout's direction.
    """
    events = find_consolidation_breakouts(
        df, atr, min_bars=min_bars, max_range_atr_mult=max_range_atr_mult, breakout_atr_mult=breakout_atr_mult
    )

    levels: list[TradeLevel] = []
    for event in events:
        profile = profile_over_window(
            df, event.range_start, event.range_end, num_bins=num_bins, value_area_pct=value_area_pct
        )
        if profile is None:
            continue

        levels.append(
            TradeLevel(
                timestamp=event.breakout_date,
                price=profile.poc_price,
                direction=event.direction,
                setup_kind="volume_accumulation",
                window_start=event.range_start,
                window_end=event.range_end,
                metadata={
                    "range_high": event.range_high,
                    "range_low": event.range_low,
                    "poc_volume": profile.poc_volume,
                    "value_area_low": profile.val,
                    "value_area_high": profile.vah,
                },
            )
        )

    return levels

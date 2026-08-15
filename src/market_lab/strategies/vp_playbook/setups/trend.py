"""Volume Setup #2: Trend.

A strong trend is thin on volume -- price moves too fast for institutions
to build much of a position at any one level -- except at the pauses where
price parks for a few bars, forming a "volume cluster" within the trend.
This reuses the same rotation-then-breakout shape as Setup #1
(`consolidation.find_consolidation_breakouts`), but only keeps events whose
breakout *continues* the trend already in place (per
`structure.current_bias`, evaluated just before the rotation started)
rather than initiates a fresh one -- matching the book's framing of this
setup as a continuation pattern, distinct from Setup #1's "brand new
rotation, no prior trend required."
"""

from __future__ import annotations

import pandas as pd
from market_lab.core.structure import analyze_structure, current_bias

from market_lab.scanning.consolidation import find_consolidation_breakouts
from market_lab.scanning.profile_shapes import profile_over_window
from .base import TradeLevel

_BIAS_TO_DIRECTION = {"up": "long", "down": "short"}


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    min_bars: int = 5,
    max_range_atr_mult: float = 1.5,
    breakout_atr_mult: float = 1.0,
    num_bins: int = 24,
    value_area_pct: float = 0.70,
) -> list[TradeLevel]:
    """Detect Trend setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `structure.analyze_structure` for the
            surrounding-trend bias check.
        min_bars/max_range_atr_mult/breakout_atr_mult: passed to
            `find_consolidation_breakouts`.
        num_bins/value_area_pct: passed to the sub-window's
            `compute_volume_profile` call.

    Returns:
        One TradeLevel per rotation+breakout that continues the bias
        already established before the rotation began, priced at the
        rotation's Volume Profile POC.
    """
    events = find_consolidation_breakouts(
        df, atr, min_bars=min_bars, max_range_atr_mult=max_range_atr_mult, breakout_atr_mult=breakout_atr_mult
    )
    if not events:
        return []

    _, structure_events = analyze_structure(df, lookback=swing_lookback)

    levels: list[TradeLevel] = []
    for event in events:
        # Bias as of just before the rotation started -- the trend already
        # in place when the pause formed, not one the rotation's own
        # breakout might just now be creating.
        prior_events = [e for e in structure_events if e.date < event.range_start]
        bias = current_bias(prior_events)
        expected_direction = _BIAS_TO_DIRECTION.get(bias)
        if expected_direction is None or event.direction != expected_direction:
            continue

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
                setup_kind="trend",
                window_start=event.range_start,
                window_end=event.range_end,
                metadata={
                    "trend_bias": bias,
                    "range_high": event.range_high,
                    "range_low": event.range_low,
                    "poc_volume": profile.poc_volume,
                    "value_area_low": profile.val,
                    "value_area_high": profile.vah,
                },
            )
        )

    return levels

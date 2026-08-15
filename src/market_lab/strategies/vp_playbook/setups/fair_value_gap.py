"""Fair Value Gap (FVG) + heavy-volume confluence.

A 3-candle Fair Value Gap (per ICT/"smart money" terminology -- see
`market_lab.core.pd_array.find_fair_value_gaps`) is a weak, standalone
signal on its own; it becomes a strong one when its own starting edge lines
up with the starting edge of a heavy-volume zone (a Volume Accumulation
rotation, a Trend pause, or a Rejection range -- each of this package's core
setups already prices its `TradeLevel` at exactly that: the Volume Profile
POC of a heavy-volume window). This module only turns raw FVGs into
`TradeLevel`s so `price_action.add_confluences` can be used to tag a core
level whenever an FVG's edge agrees with it -- that tagging *is* the
"heavy volume zone start aligns with FVG start" rule.
"""

from __future__ import annotations

import pandas as pd
from market_lab.core.pd_array import find_fair_value_gaps

from .base import TradeLevel

_TYPE_TO_DIRECTION = {"bullish": "long", "bearish": "short"}


def detect(df: pd.DataFrame, atr: pd.Series, *, min_gap_atr_mult: float = 0.5) -> list[TradeLevel]:
    """Detect Fair Value Gap setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_gap_atr_mult: minimum gap size (top - bottom), as a multiple of
            ATR at the gap's formation bar, to keep -- "the bigger the gap,
            the better... if there is just a small gap, I don't really
            consider it a strong signal."

    Returns:
        One TradeLevel per big-enough gap, priced at the edge the gap is
        traded from -- the bottom of a bullish gap (support, "long"), or
        the top of a bearish gap (resistance, "short") -- timestamped at
        `formed_at` (the middle candle of the 3-candle pattern, matching
        `pd_array.FairValueGap`'s own convention). This is safe for the
        backtester despite the 3rd candle not having closed yet at that
        timestamp: by construction the 3rd candle's own range never
        overlaps the gap (that's what makes it a gap), so it can never be
        mistaken for an entry touch.
    """
    gaps = find_fair_value_gaps(df)
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for gap in gaps:
        i = positions.get(gap.formed_at)
        if i is None:
            continue
        bar_atr = atr.iloc[i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        gap_size = gap.top - gap.bottom
        if gap_size < min_gap_atr_mult * bar_atr:
            continue

        price = gap.bottom if gap.type == "bullish" else gap.top
        levels.append(
            TradeLevel(
                timestamp=gap.formed_at,
                price=price,
                direction=_TYPE_TO_DIRECTION[gap.type],
                setup_kind="fair_value_gap",
                window_start=gap.start_date,
                window_end=gap.end_date,
                metadata={
                    "gap_bottom": gap.bottom,
                    "gap_top": gap.top,
                    "gap_size_atr": gap_size / bar_atr,
                    "filled": gap.filled,
                },
            )
        )

    return levels

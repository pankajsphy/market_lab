"""Breaker Block retest.

An Order Block that fails -- price closes clean through it -- flips polarity:
former support becomes resistance and vice versa. `core.pd_array` models this
directly (`find_breaker_blocks`), and the flip bar is both when the level
becomes tradeable and when it becomes *known*, so unlike the Order Block setup
there is no timestamp subtlety here.

Traded from the edge price meets on the way back: the top of a bullish breaker
(now support, approached from above), the bottom of a bearish one.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.pd_array import find_breaker_blocks, find_order_blocks, zone_entry_prices
from market_lab.core.structure import analyze_structure
from market_lab.strategies.trade_level import TradeLevel

from ..common import DIRECTION_OF_TYPE


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    max_lookback: int = 20,
    min_zone_atr_mult: float = 0.0,
) -> list[TradeLevel]:
    """Detect Breaker Block retest setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback/max_lookback: passed through to the order-block scan
            the breakers are derived from.
        min_zone_atr_mult: drop breakers thinner than this multiple of ATR
            at the flip bar.

    Returns:
        One TradeLevel per breaker, timestamped at the bar the origin block
        failed, in chronological order.
    """
    _, events = analyze_structure(df, lookback=swing_lookback)
    if not events:
        return []

    blocks = find_order_blocks(df, events, max_lookback=max_lookback)
    breakers = find_breaker_blocks(blocks, df)
    idx_of = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for breaker in breakers:
        flip_i = idx_of.get(breaker.start_date)
        if flip_i is None:
            continue

        bar_atr = atr.iloc[flip_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        if (breaker.top - breaker.bottom) < min_zone_atr_mult * bar_atr:
            continue

        levels.append(
            TradeLevel(
                timestamp=breaker.start_date,
                price=float(zone_entry_prices(df, breaker)["aggressive"]),
                direction=DIRECTION_OF_TYPE[breaker.type],
                setup_kind="breaker_block_retest",
                window_start=breaker.ob_start_date,
                window_end=breaker.start_date,
                metadata={
                    "zone_bottom": breaker.bottom,
                    "zone_top": breaker.top,
                    "zone_height_atr": (breaker.top - breaker.bottom) / bar_atr,
                    "strength": breaker.strength,
                    "origin_ob_date": str(breaker.ob_start_date),
                    "filled": breaker.filled,
                },
            )
        )

    # find_breaker_blocks walks the order blocks in formation order, but a
    # block formed earlier can fail later -- so the breakers come back out of
    # order. Sorted here so every detector in this package returns levels the
    # same way.
    levels.sort(key=lambda lv: idx_of[lv.timestamp])
    return levels

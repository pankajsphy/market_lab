"""Order Block retest.

The last opposite-coloured candle before a BOS/ChoCH impulse marks where the
move originated; price returning to it is the classic continuation entry.
`core.pd_array.find_order_blocks` finds the zone, and the level is priced at
the edge price would touch first on the way back -- the top of a bullish
(demand) block, the bottom of a bearish (supply) one, which is exactly
`zone_entry_prices`' "aggressive" entry.

The level is timestamped at the block's `event_date` -- the BOS bar -- not at
the block candle itself. The block candle *precedes* the break, so timestamping
there would let the backtester fill an entry on bars that happened before the
setup could possibly have been recognised.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.pd_array import find_order_blocks, zone_entry_prices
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
    """Detect Order Block retest setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `structure.analyze_structure`.
        max_lookback: how far back of the break to look for the block candle.
        min_zone_atr_mult: drop blocks thinner than this multiple of ATR at
            the break -- a one-tick "zone" is noise, not a level.

    Returns:
        One TradeLevel per order block, priced at the zone edge price meets
        first, timestamped at the BOS/ChoCH bar that revealed it.
    """
    _, events = analyze_structure(df, lookback=swing_lookback)
    if not events:
        return []

    blocks = find_order_blocks(df, events, max_lookback=max_lookback)
    idx_of = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for block in blocks:
        event_i = idx_of.get(block.event_date)
        if event_i is None:
            continue

        bar_atr = atr.iloc[event_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        if (block.top - block.bottom) < min_zone_atr_mult * bar_atr:
            continue

        levels.append(
            TradeLevel(
                timestamp=block.event_date,
                price=float(zone_entry_prices(df, block)["aggressive"]),
                direction=DIRECTION_OF_TYPE[block.type],
                setup_kind="order_block_retest",
                window_start=block.start_date,
                window_end=block.event_date,
                metadata={
                    "zone_bottom": block.bottom,
                    "zone_top": block.top,
                    "zone_height_atr": (block.top - block.bottom) / bar_atr,
                    "strength": block.strength,
                    "filled": block.filled,
                },
            )
        )

    return levels

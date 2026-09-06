"""LuxAlgo-style order block retest -- an independent second opinion on
`order_block_retest`.

`core.smc_luxalgo.find_order_blocks` anchors a block to the most extreme
*parsed* candle across the whole impulse leg (the origin of the move), where
`core.pd_array.find_order_blocks` takes the last opposite-coloured candle
immediately before the break. Same idea, materially different zones, and the
two disagreeing on a name is itself information -- which is why both are
measured rather than one being picked as canonical.

Two details this detector has to reconstruct, because the LuxAlgo port doesn't
carry them on the block:

- **When the block became known.** `SmcOrderBlock.start_date` is the anchor
  candle *inside* the leg, before the breakout. The block is only knowable at
  the structure event that produced it, so each block is matched back to the
  event whose `[level_date, date)` window contains its anchor.
- **Blocks already mitigated.** `find_order_blocks` returns only the still-active
  blocks (it deletes mitigated ones, matching the source script), so a
  historical sweep sees fewer blocks the further back it looks. That is the
  upstream behaviour, not something worked around here -- `max_blocks` is
  raised instead, so a backtest window isn't limited to the source's chart
  default of 5.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.smc_luxalgo import (
    detect_structure_events,
    find_leg_pivots,
    find_order_blocks,
)
from market_lab.strategies.trade_level import TradeLevel

from ..common import DIRECTION_OF_TYPE


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    leg_size: int = 5,
    atr_length: int = 200,
    mitigation: str = "highlow",
    max_blocks: int = 100,
) -> list[TradeLevel]:
    """Detect LuxAlgo-style order block retests.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        leg_size: pivot leg length for `find_leg_pivots` (LuxAlgo's swing
            structure uses 50, its internal structure 5).
        atr_length/mitigation: passed to `smc_luxalgo.find_order_blocks`.
        max_blocks: how many still-active blocks to keep. Defaults far above
            the source's chart default of 5, which would otherwise leave a
            multi-year backtest with a handful of levels.

    Returns:
        One TradeLevel per block, priced at the edge price meets first,
        timestamped at the structure event that revealed it.
    """
    pivots = find_leg_pivots(df, leg_size)
    if not pivots:
        return []

    events = detect_structure_events(df, pivots)
    if not events:
        return []

    blocks = find_order_blocks(
        df, events, atr_length=atr_length, mitigation=mitigation, max_blocks=max_blocks
    )
    idx_of = {date: i for i, date in enumerate(df.index)}

    # Anchor -> the event whose impulse leg contains it. Built once rather than
    # rescanned per block; events are few and this stays linear.
    known_at: dict[int, int] = {}
    for event in events:
        start_i, end_i = idx_of.get(event.level_date), idx_of.get(event.date)
        if start_i is None or end_i is None:
            continue
        for i in range(start_i, end_i):
            known_at.setdefault(i, end_i)

    levels: list[TradeLevel] = []
    for block in blocks:
        anchor_i = idx_of.get(block.start_date)
        if anchor_i is None:
            continue
        event_i = known_at.get(anchor_i)
        if event_i is None:
            continue

        bar_atr = atr.iloc[event_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        levels.append(
            TradeLevel(
                timestamp=df.index[event_i],
                price=float(block.top if block.bias == "bullish" else block.bottom),
                direction=DIRECTION_OF_TYPE[block.bias],
                setup_kind="smc_order_block",
                window_start=block.start_date,
                window_end=df.index[event_i],
                metadata={
                    "zone_bottom": block.bottom,
                    "zone_top": block.top,
                    "zone_height_atr": (block.top - block.bottom) / bar_atr,
                    "anchor_date": str(block.start_date),
                },
            )
        )

    levels.sort(key=lambda lv: idx_of[lv.timestamp])
    return levels

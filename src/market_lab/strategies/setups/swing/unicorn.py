"""Unicorn: a Breaker Block and a Fair Value Gap of the same bias whose price
ranges overlap.

Two independent reasons to expect a reaction at the same prices, which is the
whole premise of the model -- `core.pd_array.find_unicorn_setups` describes it
as "a higher-probability PD Array stack". The level is priced at the overlap's
near edge (its top for a bullish stack, bottom for a bearish one).

Why the overlap is paired here rather than by calling `find_unicorn_setups`:
that helper (via `find_zone_confluence`) collapses each pair into one zone
dated `min(breaker.start_date, fvg.start_date)`, which is right for drawing a
box back to where the structure began but wrong for a backtest. The setup is
only *known* once both halves exist -- the later of the two -- and dating it
from the earlier one would let the simulator fill entries from before the
breaker had even formed. Keeping the component zones lets that date be
computed; the overlap rule itself is the same one `find_zone_confluence` uses.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.pd_array import (
    find_breaker_blocks,
    find_fair_value_gaps,
    find_order_blocks,
)
from market_lab.core.structure import analyze_structure
from market_lab.strategies.trade_level import TradeLevel

from ..common import DIRECTION_OF_TYPE


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    max_lookback: int = 20,
    min_overlap_atr_mult: float = 0.0,
) -> list[TradeLevel]:
    """Detect Unicorn (breaker + FVG confluence) setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback/max_lookback: passed through to the order-block scan
            the breakers are derived from.
        min_overlap_atr_mult: drop stacks whose overlap is thinner than this
            multiple of ATR -- a one-cent overlap is a coincidence, not a
            confluence.

    Returns:
        One TradeLevel per overlapping breaker/FVG pair, timestamped at
        whichever of the two formed last.
    """
    _, events = analyze_structure(df, lookback=swing_lookback)
    if not events:
        return []

    breakers = find_breaker_blocks(find_order_blocks(df, events, max_lookback=max_lookback), df)
    gaps = find_fair_value_gaps(df)
    if not breakers or not gaps:
        return []

    idx_of = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for breaker in breakers:
        for gap in gaps:
            if breaker.type != gap.type:
                continue

            bottom = max(breaker.bottom, gap.bottom)
            top = min(breaker.top, gap.top)
            if bottom >= top:
                continue

            breaker_i = idx_of.get(breaker.start_date)
            gap_i = idx_of.get(gap.formed_at)
            if breaker_i is None or gap_i is None:
                continue

            known_i = max(breaker_i, gap_i)
            bar_atr = atr.iloc[known_i]
            if pd.isna(bar_atr) or bar_atr <= 0:
                continue
            if (top - bottom) < min_overlap_atr_mult * bar_atr:
                continue

            levels.append(
                TradeLevel(
                    timestamp=df.index[known_i],
                    price=float(top if breaker.type == "bullish" else bottom),
                    direction=DIRECTION_OF_TYPE[breaker.type],
                    setup_kind="unicorn",
                    window_start=df.index[min(breaker_i, gap_i)],
                    window_end=df.index[known_i],
                    metadata={
                        "overlap_bottom": bottom,
                        "overlap_top": top,
                        "overlap_atr": (top - bottom) / bar_atr,
                        "breaker_date": str(breaker.start_date),
                        "fvg_date": str(gap.formed_at),
                        "strength": breaker.strength,
                    },
                )
            )

    levels.sort(key=lambda lv: idx_of[lv.timestamp])
    return levels

"""Liquidity sweep reversal: price runs a resting pool of stops, fails to hold
beyond it, and reverses back through the level.

`core.liquidity.find_liquidity_levels` already tracks both halves of this --
where the unswept pools sit, and how each one was eventually taken. The
distinction that matters is its `swept_kind`: a "wick" sweep reached in, took
the stops and closed back off the level (the reversal), while a "close" sweep
closed through, meaning the pool is simply spent and there is nothing to fade.
Only "wick" sweeps are traded here.

The direction is against the sweep: buyside liquidity (resting above a swing
high) being run and rejected is a short, sellside is a long. The level is the
swept price itself -- the entry is the retest of the level price just reclaimed.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.liquidity import find_liquidity_levels
from market_lab.core.structure import find_swings
from market_lab.strategies.trade_level import TradeLevel

_DIRECTION_OF_SIDE = {"buyside": "short", "sellside": "long"}


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    tolerance_atr: float = 0.1,
    max_swept_per_side: int = 6,
    min_pool_size: int = 1,
) -> list[TradeLevel]:
    """Detect liquidity-sweep reversal setups.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `structure.find_swings`.
        tolerance_atr/max_swept_per_side: passed to `find_liquidity_levels`.
        min_pool_size: require this many near-equal swings stacked at the
            level. Raising it to 2 keeps only equal-highs/equal-lows pools,
            where the resting stops are densest.

    Returns:
        One TradeLevel per wick-swept pool, timestamped at the sweep bar and
        directed against it.
    """
    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    liquidity = find_liquidity_levels(
        df, swings, tolerance_atr=tolerance_atr, max_swept_per_side=max_swept_per_side
    )
    idx_of = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for level in liquidity:
        if not level.swept or level.swept_kind != "wick":
            continue
        if level.pool_size < min_pool_size:
            continue

        sweep_i = idx_of.get(level.swept_date)
        if sweep_i is None:
            continue
        bar_atr = atr.iloc[sweep_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        levels.append(
            TradeLevel(
                timestamp=level.swept_date,
                price=float(level.price),
                direction=_DIRECTION_OF_SIDE[level.side],
                setup_kind="liquidity_sweep_reversal",
                window_start=level.start_date,
                window_end=level.swept_date,
                metadata={
                    "side": level.side,
                    "pool_size": level.pool_size,
                    "swept_kind": level.swept_kind,
                },
            )
        )

    return levels

"""Volume-Weighted Order Block Zones.

Thin wrapper turning `market_lab.core.pd_array.find_volume_weighted_order_blocks`
zones into `TradeLevel`s -- see that function's docstring for the full detection
mechanism (raw-pivot order block + ATR-displacement confirmation + volume-strength
filter + directional invalidation). Ported from the documented methodology of the
TradingView indicator "Volume-Weighted Order Block Zones" [BigBeluga]; the Pine
Script source itself wasn't accessible, only its published description.

Retest tracking needs no bespoke logic here: once a confirmed zone becomes a
TradeLevel, `scanning.scanner.run_setups`'s existing untouched-level check (shared
by every other setup) is exactly "has price come back and touched this level yet" --
the same thing the original indicator's "B"/"S" retest labels are pointing at.
"""

from __future__ import annotations

import pandas as pd
from market_lab.core.pd_array import find_volume_weighted_order_blocks

from .base import TradeLevel

_TYPE_TO_DIRECTION = {"bullish": "long", "bearish": "short"}


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 5,
    displacement: float = 1.0,
    atr_period: int = 100,
    vol_window: int = 20,
    min_vol_strength: float = 0.0,
    max_lookback: int = 20,
) -> list[TradeLevel]:
    """Detect Volume-Weighted Order Block setups.

    Args:
        df: OHLCV DataFrame.
        atr: unused directly (the zone detector computes its own ATR at
            `atr_period`, which defaults to a much longer smoothing window
            than the ATR most other setups in this package take as a
            parameter) -- kept for interface parity with every other
            `detect(df, atr, **kwargs)` setup so `scanning.scanner.run_setups`
            can call it identically.
        swing_lookback, displacement, atr_period, vol_window,
            min_vol_strength, max_lookback: passed straight through to
            `pd_array.find_volume_weighted_order_blocks`.

    Returns:
        One TradeLevel per *confirmed, not-yet-invalidated* block, priced at
        its near/tradeable edge (top of a bullish block, bottom of a bearish
        one -- the edge price retraces to for a retest entry), timestamped
        at `confirmed_date` (not the formation bar: the block isn't actually
        known to be a real order block, tradeable by the backtester, until
        the ATR-displacement trigger has been crossed).
    """
    blocks = find_volume_weighted_order_blocks(
        df,
        swing_lookback=swing_lookback,
        displacement=displacement,
        atr_period=atr_period,
        vol_window=vol_window,
        min_vol_strength=min_vol_strength,
        max_lookback=max_lookback,
    )

    levels: list[TradeLevel] = []
    for block in blocks:
        if not block.confirmed or block.filled:
            continue

        price = block.top if block.type == "bullish" else block.bottom
        levels.append(
            TradeLevel(
                timestamp=block.confirmed_date,
                price=price,
                direction=_TYPE_TO_DIRECTION[block.type],
                setup_kind="volume_weighted_order_block",
                window_start=block.start_date,
                window_end=block.end_date,
                metadata={
                    "top": block.top,
                    "bottom": block.bottom,
                    "trigger_price": block.trigger_price,
                    "volume_strength": block.volume_strength,
                },
            )
        )

    return levels

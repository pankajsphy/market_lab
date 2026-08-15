"""Reversal trade: a wrapper over any setup's TradeLevels, not a fourth
setup (matching the book's own framing -- "you can apply this method also
to all the volume setups"). If price never gives the expected reaction to
a level and instead closes decisively through it, flip bias and trade the
same price level in the opposite direction.
"""

from __future__ import annotations

import pandas as pd

from .base import TradeLevel

_OPPOSITE = {"long": "short", "short": "long"}


def apply_reversals(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    atr: pd.Series,
    *,
    fail_atr_mult: float = 1.0,
    max_lookahead: int = 20,
) -> list[TradeLevel]:
    """For each level, scan forward from its timestamp for whichever comes
    first: a close moving `fail_atr_mult` * ATR in the level's own
    direction (it worked as planned -- no reversal), or that same distance
    *against* it (it failed -- per the book's reversal-trade rule, "the
    price must not respect your original support/resistance level at all
    and it must shoot past it"). Only failures produce a reversal; levels
    that work, or that are still undetermined after `max_lookahead` bars,
    produce nothing.

    Args:
        df: the same OHLCV DataFrame the levels were detected on.
        levels: TradeLevels from any setup detector.
        atr: `market_lab.core.indicators.atr(df)`.
        fail_atr_mult: how many ATRs price must move (measured by close)
            to count as "worked" or "failed".
        max_lookahead: bars to search forward before giving up (an
            undetermined level produces no reversal, same as a working one).

    Returns:
        Reversal TradeLevels only (`setup_kind="reversal"`, priced at the
        original level, direction flipped) -- the caller decides whether
        to keep, drop, or separately track the original failed levels.
        `metadata` carries `original_setup`/`original_direction`/
        `original_timestamp` alongside a copy of the original level's own
        metadata.
    """
    positions = {date: i for i, date in enumerate(df.index)}
    n = len(df)
    reversals: list[TradeLevel] = []

    for level in levels:
        i = positions.get(level.timestamp)
        if i is None:
            continue
        bar_atr = atr.iloc[i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        threshold = fail_atr_mult * bar_atr
        sign = 1 if level.direction == "long" else -1

        for j in range(i + 1, min(i + 1 + max_lookahead, n)):
            move = sign * (df["close"].iloc[j] - level.price)
            if move >= threshold:
                break  # worked as originally planned -- no reversal
            if move <= -threshold:
                reversals.append(
                    TradeLevel(
                        timestamp=df.index[j],
                        price=level.price,
                        direction=_OPPOSITE[level.direction],
                        setup_kind="reversal",
                        window_start=level.window_start,
                        window_end=level.window_end,
                        confluences=list(level.confluences),
                        metadata={
                            **level.metadata,
                            "original_setup": level.setup_kind,
                            "original_direction": level.direction,
                            "original_timestamp": level.timestamp,
                        },
                    )
                )
                break

    return reversals

"""Regular RSI divergence, traded as a reversal.

Price makes the more extreme swing and RSI refuses to confirm it -- the trend
running out of breath. Regular only: hidden divergence argues *continuation*,
which is the opposite trade, and measuring both under one key would average
two ideas into one meaningless column.

**RSI alone, deliberately.** `core.divergence` runs six oscillators, and
registering one setup each would put six thin columns in the probability
table for a single idea. RSI is what the literature names as the standard,
so it is the one that gets a measured baseline; the others can be added once
there is something to beat.

**Causality.** `structure.find_swings` centres its window, so the second pivot
is not identifiable until `swing_lookback` bars after it printed. The level is
therefore dated at that later bar, never at the pivot -- dating it at the
pivot would let the backtester fill an entry from a bar on which nobody could
have known the divergence existed, and inflate every rate it produces.

**What the measurement said: no edge.** Swing, 208 filled trades, 51.9% win
and +0.03 avg R; intraday, 640 filled -- a real sample, not a thin one --
48.8% and -0.06 avg R. A coin flip either way.

`min_agreement` was added to test whether confluence is what carries it. It
is not: intraday goes 48.8% at one oscillator to 50.6% at five, discarding
72% of the sample to gain 1.8 points, which is inside noise. Kept registered
anyway, because "this well-known signal does nothing on these names" is a
result worth being able to re-measure rather than a reason to delete the code.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.divergence import (
    OSCILLATORS,
    cluster_divergences,
    find_divergences,
    oscillator_series,
)
from market_lab.core.structure import find_swings
from market_lab.strategies.trade_level import TradeLevel

from ..common import bar_atr_at, positions

# A divergence argues against the swing it forms on: a bearish one says the
# high fails, so the trade is short.
_DIRECTION = {"bearish": "short", "bullish": "long"}


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    swing_lookback: int = 3,
    min_bars_apart: int = 8,
    max_bars_apart: int = 60,
    min_agreement: int = 1,
) -> list[TradeLevel]:
    """Detect regular RSI divergences.

    Args:
        df: OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        swing_lookback: passed to `find_swings`, and the confirmation lag.
        min_bars_apart/max_bars_apart: passed to `find_divergences`.
        min_agreement: require this many of the six oscillators to show the
            same divergence on the same pivot pair. 1 measures RSI alone;
            raising it measures whether confluence is what carries the edge.

    Returns:
        One TradeLevel per divergence, priced at the second pivot and
        timestamped at the bar it became knowable.
    """
    if df.empty:
        return []

    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    series = oscillator_series(df, "rsi")
    if series is None:
        return []

    found = find_divergences(
        df, series, name="rsi", swings=swings, kinds=("regular",),
        min_bars_apart=min_bars_apart, max_bars_apart=max_bars_apart,
        swing_lookback=swing_lookback,
    )
    if not found:
        return []

    agreement: dict[tuple, int] = {}
    if min_agreement > 1:
        every = []
        for name in OSCILLATORS:
            other = oscillator_series(df, name)
            if other is None:
                continue
            every += find_divergences(
                df, other, name=name, swings=swings, kinds=("regular",),
                min_bars_apart=min_bars_apart, max_bars_apart=max_bars_apart,
                swing_lookback=swing_lookback,
            )
        agreement = {
            (c.prior_date, c.recent_date, c.direction): c.agreement
            for c in cluster_divergences(every)
        }

    index_of = positions(df)
    levels: list[TradeLevel] = []
    for d in found:
        if min_agreement > 1:
            key = (d.prior_date, d.recent_date, d.direction)
            if agreement.get(key, 1) < min_agreement:
                continue

        pivot_i = index_of.get(d.recent_date)
        if pivot_i is None:
            continue
        # The bar the divergence became knowable, not the pivot. See the
        # module docstring -- this is the whole causality of the setup.
        known_i = pivot_i + swing_lookback
        if known_i >= len(df):
            continue
        if bar_atr_at(atr, known_i) is None:
            continue

        levels.append(
            TradeLevel(
                timestamp=df.index[known_i],
                price=float(d.recent_price),
                direction=_DIRECTION[d.direction],
                setup_kind="rsi_divergence_reversal",
                window_start=d.prior_date,
                window_end=d.recent_date,
                metadata={
                    "oscillator": "rsi",
                    "kind": d.kind,
                    "bars_apart": d.bars_apart,
                    "price_change_pct": d.price_change_pct,
                    "rsi_change": d.osc_change,
                    "confirmation_lag_bars": swing_lookback,
                },
            )
        )

    levels.sort(key=lambda lv: lv.timestamp)
    return levels

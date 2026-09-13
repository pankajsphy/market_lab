"""Opening-range break and retest.

The first bars of a session set a range that the day's participants have
agreed on; a decisive break of it is the day picking a side, and the retest of
the broken edge is the entry. The level is the broken edge itself, timestamped
at the break bar -- so the backtester fills only on a genuine return to it,
never on the break candle that produced it.

One level per session at most: once the range has broken one way, a later
break the other way is a different day's story, not a second signal.

**`min_momentum_atr` is Lesson 17's one addition to this setup**, and it is
off by default. The lesson claims "the cleanest breakouts have real momentum
behind them. A slow, drifting break is often a fake-out" -- which is a
testable statement about how far past the edge the breaking bar closes. It
defaults to 0.0 so every measurement already stored against this key stays
comparable; raising it is how the claim gets tested rather than repeated.
See `docs/opening_range.md` for what the sweep said.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    range_bars: int = 2,
    min_range_atr_mult: float = 0.0,
    max_range_atr_mult: float = 3.0,
    min_momentum_atr: float = 0.0,
) -> list[TradeLevel]:
    """Detect opening-range break-and-retest setups.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        range_bars: how many bars from the open form the range (2 x 15min =
            the conventional first half hour).
        min_range_atr_mult: skip sessions whose opening range is thinner than
            this multiple of ATR -- a flat open has no range to break.
        max_range_atr_mult: skip sessions that open with a range already wider
            than this, where a "break" is just continued volatility.
        min_momentum_atr: how far beyond the edge the breaking bar must close,
            in ATR (Lesson 17's "real momentum behind them"). 0.0 accepts any
            close through the edge, which is the original behaviour.

    Returns:
        At most one TradeLevel per session, priced at the broken range edge
        and timestamped at the bar that closed through it.
    """
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for session in split_into_sessions(df):
        sdf = session.df
        if len(sdf) <= range_bars:
            continue

        opening = sdf.iloc[:range_bars]
        high = float(opening["high"].max())
        low = float(opening["low"].min())
        span = high - low

        bar_atr = atr.iloc[positions[opening.index[-1]]]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        if not (min_range_atr_mult * bar_atr <= span <= max_range_atr_mult * bar_atr):
            continue

        for timestamp, bar in sdf.iloc[range_bars:].iterrows():
            close = float(bar["close"])
            if close > high:
                price, direction = high, "long"
            elif close < low:
                price, direction = low, "short"
            else:
                continue

            # Lesson 17: a drifting break is a fake-out. Measured as how far
            # past the edge the bar actually closed. `continue`, not `break`:
            # a limp first poke through the edge should not consume the
            # session's one signal, because a decisive break may still follow.
            momentum = abs(close - price) / bar_atr
            if min_momentum_atr > 0 and momentum < min_momentum_atr:
                continue

            levels.append(
                TradeLevel(
                    timestamp=timestamp,
                    price=price,
                    direction=direction,
                    setup_kind="opening_range_break_retest",
                    window_start=opening.index[0],
                    window_end=opening.index[-1],
                    metadata={
                        "session_date": str(session.date),
                        "range_high": high,
                        "range_low": low,
                        "range_atr": span / bar_atr,
                        "break_close": close,
                        "momentum_atr": momentum,
                    },
                )
            )
            break

    return levels

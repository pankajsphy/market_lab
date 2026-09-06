"""Initial-balance failure fade.

The initial balance is the range of the session's first hour -- where the
day's two-sided auction settled before the rest of the session had its say.
Price probing outside it and then closing back *inside* is the auction
rejecting the new prices: the probe found no business up there, and the day
reverts toward the balance it came from. The level is the IB edge that failed,
and the trade is directed back into the range.

Named for the failure rather than the extension because the successful
extension -- break the edge, pull back to it, continue -- is
`opening_range_break_retest` with a longer opening window, and measuring the
same rule twice under two names would put a duplicate column in the
probability table rather than a second piece of evidence. The failure is the
genuinely different half of what the initial balance tells you.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    ib_bars: int = 4,
    min_probe_atr_mult: float = 0.25,
    max_per_session: int = 1,
) -> list[TradeLevel]:
    """Detect initial-balance failure fades.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        ib_bars: bars forming the initial balance (4 x 15min = the first hour).
        min_probe_atr_mult: how far beyond the IB edge the probe must reach,
            as a multiple of ATR, before failing back inside. Without it, a
            one-tick poke counts as a rejected extension.
        max_per_session: cap on levels from a single session.

    Returns:
        One TradeLevel per failed probe, priced at the IB edge that failed and
        directed back into the range.
    """
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for session in split_into_sessions(df):
        sdf = session.df
        if len(sdf) <= ib_bars:
            continue

        ib = sdf.iloc[:ib_bars]
        ib_high = float(ib["high"].max())
        ib_low = float(ib["low"].min())

        emitted = 0
        for timestamp, bar in sdf.iloc[ib_bars:].iterrows():
            if emitted >= max_per_session:
                break

            bar_atr = atr.iloc[positions[timestamp]]
            if pd.isna(bar_atr) or bar_atr <= 0:
                continue

            high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
            probe = min_probe_atr_mult * bar_atr

            if high >= ib_high + probe and close < ib_high:
                price, direction, side = ib_high, "short", "high"
            elif low <= ib_low - probe and close > ib_low:
                price, direction, side = ib_low, "long", "low"
            else:
                continue

            levels.append(
                TradeLevel(
                    timestamp=timestamp,
                    price=price,
                    direction=direction,
                    setup_kind="initial_balance_failure",
                    window_start=ib.index[0],
                    window_end=ib.index[-1],
                    metadata={
                        "session_date": str(session.date),
                        "ib_high": ib_high,
                        "ib_low": ib_low,
                        "side": side,
                        "probe_atr": (high - ib_high if side == "high" else ib_low - low) / bar_atr,
                    },
                )
            )
            emitted += 1

    return levels

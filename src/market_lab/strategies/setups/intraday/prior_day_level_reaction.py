"""Prior-day high / low reaction (PDH / PDL).

Yesterday's extremes are the levels everyone can see, so they are where the
day's first real decision gets made -- reject and the range holds, break and
the day trends. This trades the rejection: PDH as resistance (short), PDL as
support (long), both known from the moment the session opens.

`smc_luxalgo.compute_prior_period_high_low` computes the same thing but only
for the *most recent* completed period -- it exists to draw one pair of lines
on a live chart. A backtest needs the pair that was live on each historical
session, so the per-session scan is done here from
`core.sessions.split_into_sessions`, using the same "previous completed day"
definition.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel

from ..common import is_intraday


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_range_atr_mult: float = 0.5,
    sides: tuple[str, ...] = ("high", "low"),
) -> list[TradeLevel]:
    """Detect prior-day level reactions.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_range_atr_mult: skip a session whose prior day spanned less than
            this multiple of ATR, where PDH and PDL are barely apart.
        sides: which prior-day levels to trade.

    Returns:
        Up to two TradeLevels per session (PDH short, PDL long), timestamped
        at that session's opening bar.
    """
    # On daily bars every "session" is one bar, and this rule would silently
    # become "the previous bar's high/low" -- a different setup entirely.
    if not is_intraday(df):
        return []

    sessions = split_into_sessions(df)
    if len(sessions) < 2:
        return []

    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for previous, session in zip(sessions, sessions[1:]):
        prior_high = float(previous.df["high"].max())
        prior_low = float(previous.df["low"].min())
        open_ts = session.df.index[0]

        bar_atr = atr.iloc[positions[open_ts]]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        if (prior_high - prior_low) < min_range_atr_mult * bar_atr:
            continue

        for side, price, direction in (("high", prior_high, "short"), ("low", prior_low, "long")):
            if side not in sides:
                continue
            levels.append(
                TradeLevel(
                    timestamp=open_ts,
                    price=price,
                    direction=direction,
                    setup_kind="prior_day_level_reaction",
                    window_start=previous.df.index[0],
                    window_end=previous.df.index[-1],
                    metadata={
                        "session_date": str(session.date),
                        "prior_session_date": str(previous.date),
                        "side": side,
                        "prior_high": prior_high,
                        "prior_low": prior_low,
                        "prior_range_atr": (prior_high - prior_low) / bar_atr,
                    },
                )
            )

    return levels

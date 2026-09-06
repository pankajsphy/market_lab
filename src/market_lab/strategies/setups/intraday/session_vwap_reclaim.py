"""Session VWAP reclaim.

Price spends a stretch of the session on one side of its volume-weighted
average, then closes back across it. The reclaim is the signal; the level is
VWAP itself, so the entry is the retest of the line just reclaimed rather than
the reclaim bar's close.

`indicators.anchored_vwap` is called once per session slice -- exactly the
"for the conventional intraday VWAP that resets each trading day, call this
once per session" case its own docstring describes.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.indicators import anchored_vwap
from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_bars_away: int = 3,
    warmup_bars: int = 2,
    max_per_session: int = 2,
) -> list[TradeLevel]:
    """Detect session VWAP reclaims.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_bars_away: how many consecutive bars price must have held on the
            other side before a cross counts as a reclaim. Without this every
            oscillation across the line is a signal.
        warmup_bars: skip the first bars of a session, where VWAP is only an
            average of one or two bars and price crossing it means nothing.
        max_per_session: cap on levels from a single session.

    Returns:
        One TradeLevel per reclaim, priced at VWAP and directed with the cross.
    """
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for session in split_into_sessions(df):
        sdf = session.df
        if len(sdf) <= warmup_bars + min_bars_away:
            continue

        session_vwap = anchored_vwap(sdf)
        side = (sdf["close"] > session_vwap).astype(float)
        side[session_vwap.isna()] = float("nan")

        run = 0
        previous = None
        emitted = 0
        for i, timestamp in enumerate(sdf.index):
            current = side.iloc[i]
            if pd.isna(current):
                continue

            if previous is None or current == previous:
                run += 1
                previous = current
                continue

            bars_on_other_side = run
            crossed_after_a_real_run = run >= min_bars_away and i >= warmup_bars
            run, previous = 1, current
            if not crossed_after_a_real_run or emitted >= max_per_session:
                continue

            price = float(session_vwap.iloc[i])
            bar_atr = atr.iloc[positions[timestamp]]
            if pd.isna(bar_atr) or bar_atr <= 0:
                continue

            levels.append(
                TradeLevel(
                    timestamp=timestamp,
                    price=price,
                    direction="long" if current == 1.0 else "short",
                    setup_kind="session_vwap_reclaim",
                    window_start=sdf.index[0],
                    window_end=timestamp,
                    metadata={
                        "session_date": str(session.date),
                        "bars_on_other_side": bars_on_other_side,
                        "reclaim_close": float(sdf["close"].iloc[i]),
                    },
                )
            )
            emitted += 1

    return levels

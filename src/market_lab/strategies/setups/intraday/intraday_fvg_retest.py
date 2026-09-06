"""Intraday Fair Value Gap retest -- same-session gaps only.

`core.pd_array.find_fair_value_gaps` finds the 3-candle imbalance on any
frame, but on intraday data its results include the overnight gap between one
session's close and the next session's open. That is a different phenomenon
with a different cause, and it is already covered as NDOG. Keeping only gaps
whose three candles fall inside one session leaves the intraday imbalance
proper: a gap opened by a burst of one-sided flow during the day.

Traded from the edge the gap is approached from -- the bottom of a bullish gap,
the top of a bearish one -- matching the existing `vp_playbook` FVG setup so
the two stay comparable across horizons.
"""

from __future__ import annotations

import pandas as pd

from market_lab.core.pd_array import find_fair_value_gaps
from market_lab.core.sessions import split_into_sessions
from market_lab.strategies.trade_level import TradeLevel

from ..common import DIRECTION_OF_TYPE


def detect(
    df: pd.DataFrame,
    atr: pd.Series,
    *,
    min_gap_atr_mult: float = 0.25,
    max_gaps_per_side: int = 50,
) -> list[TradeLevel]:
    """Detect same-session Fair Value Gap retests.

    Args:
        df: intraday OHLCV DataFrame.
        atr: `market_lab.core.indicators.atr(df)`.
        min_gap_atr_mult: minimum gap height as a multiple of ATR at the gap's
            middle candle. Lower than the daily setup's default because
            intraday gaps are proportionally smaller.
        max_gaps_per_side: passed to `find_fair_value_gaps`.

    Returns:
        One TradeLevel per qualifying same-session gap, timestamped at the
        gap's middle candle (`formed_at`), matching `pd_array.FairValueGap`.
    """
    if len(df) < 3:
        return []

    session_of = {}
    for session in split_into_sessions(df):
        for timestamp in session.df.index:
            session_of[timestamp] = session.date

    gaps = find_fair_value_gaps(df, max_gaps_per_side=max_gaps_per_side)
    positions = {date: i for i, date in enumerate(df.index)}

    levels: list[TradeLevel] = []
    for gap in gaps:
        i = positions.get(gap.formed_at)
        if i is None or i == 0 or i + 1 >= len(df):
            continue

        # The gap spans the bar before `formed_at` through the bar after it.
        span = {session_of.get(df.index[i - 1]), session_of.get(gap.formed_at), session_of.get(df.index[i + 1])}
        if len(span) != 1:
            continue

        bar_atr = atr.iloc[i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        height = gap.top - gap.bottom
        if height < min_gap_atr_mult * bar_atr:
            continue

        levels.append(
            TradeLevel(
                timestamp=gap.formed_at,
                price=float(gap.bottom if gap.type == "bullish" else gap.top),
                direction=DIRECTION_OF_TYPE[gap.type],
                setup_kind="intraday_fvg_retest",
                window_start=gap.start_date,
                window_end=gap.end_date,
                metadata={
                    "session_date": str(session_of.get(gap.formed_at)),
                    "gap_bottom": gap.bottom,
                    "gap_top": gap.top,
                    "gap_size_atr": height / bar_atr,
                    "filled": gap.filled,
                },
            )
        )

    return levels

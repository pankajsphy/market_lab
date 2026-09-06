"""Helpers shared by the setup detectors in this package."""

from __future__ import annotations

import pandas as pd

# PD-array zones and SMC blocks are typed "bullish"/"bearish"; a TradeLevel is
# directed "long"/"short". One mapping, used by every detector here.
DIRECTION_OF_TYPE = {"bullish": "long", "bearish": "short"}


def positions(df: pd.DataFrame) -> dict:
    """Timestamp -> positional index, the lookup every detector needs to ask
    "did this become known before that?"."""
    return {date: i for i, date in enumerate(df.index)}


def is_intraday(df: pd.DataFrame) -> bool:
    """Whether `df` has real trading sessions -- more than one bar in at least
    one calendar day.

    Detectors that key off position within a session need this: on daily bars
    `split_into_sessions` returns one single-bar "session" per day, and a rule
    like "yesterday's high" quietly degenerates into "the previous bar's high",
    which is a different setup wearing this one's name.
    """
    from market_lab.core.sessions import split_into_sessions

    return any(len(session.df) > 1 for session in split_into_sessions(df))


def bar_atr_at(atr: pd.Series, index: int) -> float | None:
    """ATR at a positional index, or None when it isn't usable (the warm-up
    window at the start of any frame is NaN)."""
    if index < 0 or index >= len(atr):
        return None
    value = atr.iloc[index]
    if pd.isna(value) or value <= 0:
        return None
    return float(value)

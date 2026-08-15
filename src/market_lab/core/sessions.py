"""Splitting an intraday DataFrame into per-calendar-day trading sessions.

Used by session_volume_profile.py, and generically useful anywhere a
per-session reset is needed (indicators.anchored_vwap's own docstring
already anticipates this: "for the conventional intraday VWAP that resets
each trading day, call this once per session").
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from market_lab.core.volume_profile import VolumeProfile


@dataclass(kw_only=True)
class Session:
    date: object
    df: pd.DataFrame
    profile: VolumeProfile | None = None   # filled in by session_volume_profile.build_sessions
    vwap: pd.Series | None = None          # filled in by session_volume_profile.build_sessions
    start_idx: int | None = None           # filled in by session_volume_profile.assign_positions
    end_idx: int | None = None             # filled in by session_volume_profile.assign_positions


def split_into_sessions(df: pd.DataFrame) -> list[Session]:
    """Split an intraday DataFrame into calendar-day session slices.

    Mirrors pd_array.find_nwog's boundary-detection idiom: precompute a
    per-bar key (here `d.date()`, there an ISO-week tuple), then scan
    adjacent bars for a change -- rather than `pandas.groupby`, which
    doesn't preserve chronological ordering as directly and isn't used
    anywhere else in this codebase for this kind of thing.

    Returns:
        Chronological list of Session (only `date`/`df` populated). A 1-bar
        "session" (e.g. daily-or-coarser input) is still returned as-is --
        callers should tolerate small/degenerate slices.
    """
    if df.empty:
        return []

    keys = [d.date() for d in df.index]
    sessions: list[Session] = []
    start_i = 0
    for i in range(1, len(df)):
        if keys[i] == keys[i - 1]:
            continue
        sessions.append(Session(date=keys[start_i], df=df.iloc[start_i:i]))
        start_i = i
    sessions.append(Session(date=keys[start_i], df=df.iloc[start_i:]))

    return sessions

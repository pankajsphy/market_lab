"""Context filters: the difference between a setup and a high-probability setup.

A detector answers "is this pattern here?". A filter answers "is this a place
the pattern tends to work?" -- am I buying in the discount half of the range,
with the trend, at a price the volume agrees with, at a time of day worth
trading. Each filter takes the levels a detector produced and returns the
subset that passes, tagging each survivor in `level.confluences` so the reason
it survived travels with it.

They exist to be *measured*: `probabilities` runs every setup raw and again
through each filter, so "this filter raises the hit rate" is a number in the
table rather than a claim in a docstring.

Every filter is causal. A level detected on bar `t` is judged only on what was
knowable at `t` -- swings already confirmed, the trend state as of that close,
the last *completed* higher-timeframe bar. Judging it on the finished chart
would inflate every rate here, which is the exact failure this whole exercise
is meant to avoid.

Each is `apply(df, levels, **kwargs) -> list[TradeLevel]`.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from market_lab.core.pd_array import classify_zone, compute_dealing_range
from market_lab.core.sessions import split_into_sessions
from market_lab.core.structure import analyze_structure, current_bias, find_swings
from market_lab.core.trend_matrix import compute_trend_matrix
from market_lab.scanning.profile_shapes import profile_over_window
from market_lab.strategies.trade_level import TradeLevel

# Filters usable without extra inputs, in the order the sweep reports them.
FILTER_NAMES = ("pd_zone", "trend_matrix", "volume_node", "session_time")


def _tag(level: TradeLevel, name: str) -> TradeLevel:
    return replace(level, confluences=[*level.confluences, name])


def pd_zone(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    *,
    swing_lookback: int = 3,
    eq_band_pct: float = 0.05,
    allow_equilibrium: bool = False,
) -> list[TradeLevel]:
    """Keep longs in the discount half of the dealing range and shorts in the
    premium half -- the premise of the whole PD-array idea, applied as a gate
    rather than as commentary.

    A swing is only confirmed `swing_lookback` bars after the bar it sits on,
    so each level's dealing range is built from the swings confirmed by its
    own timestamp, not from the finished chart.
    """
    swings = find_swings(df, lookback=swing_lookback)
    if not swings:
        return []

    idx_of = {date: i for i, date in enumerate(df.index)}
    confirmed_at = [(idx_of[s.date] + swing_lookback, s) for s in swings if s.date in idx_of]

    wanted = {"long": "discount", "short": "premium"}
    kept: list[TradeLevel] = []
    for level in levels:
        level_i = idx_of.get(level.timestamp)
        if level_i is None:
            continue

        known = [s for confirm_i, s in confirmed_at if confirm_i <= level_i]
        dealing_range = compute_dealing_range(known)
        if dealing_range is None:
            continue

        zone = classify_zone(level.price, dealing_range, eq_band_pct=eq_band_pct)
        if zone == wanted[level.direction] or (allow_equilibrium and zone == "equilibrium"):
            kept.append(_tag(level, "pd_zone"))

    return kept


def trend_matrix(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    *,
    ms_len: int = 10,
    atr_length: int = 14,
    atr_mult: float = 4.0,
) -> list[TradeLevel]:
    """Keep only levels pointing the same way as the Market Structure Trend
    Matrix at the level's own bar.

    `compute_trend_matrix` returns a `direction` Series that is already the
    state as of each bar's close, so reading it at the level's timestamp is
    causal by construction.
    """
    result = compute_trend_matrix(df, ms_len=ms_len, atr_length=atr_length, atr_mult=atr_mult)

    kept: list[TradeLevel] = []
    for level in levels:
        if level.timestamp not in result.direction.index:
            continue
        bullish = bool(result.direction.loc[level.timestamp])
        if (level.direction == "long") == bullish:
            kept.append(_tag(level, "trend_matrix"))

    return kept


def htf_bias(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    *,
    htf_df: pd.DataFrame,
    swing_lookback: int = 3,
) -> list[TradeLevel]:
    """Keep only levels agreeing with the structural bias one timeframe up.

    Unlike the other filters this needs a second frame, which the caller
    fetches (`data.router.get_ohlcv` on a coarser ktype) -- 15min filtered by
    1h, daily by weekly. Only higher-timeframe events strictly *before* the
    level's bar are considered, so a bias set by a bar that had not closed yet
    can't be used to justify the trade.
    """
    if htf_df is None or htf_df.empty:
        return []

    _, events = analyze_structure(htf_df, lookback=swing_lookback)
    if not events:
        return []

    kept: list[TradeLevel] = []
    for level in levels:
        known = [e for e in events if e.date < level.timestamp]
        bias = current_bias(known)
        if bias is None:
            continue
        # `current_bias` returns "up"/"down", never "bullish" -- comparing
        # against "bullish" here silently kept every short and dropped every
        # long, whatever the higher timeframe was doing.
        if (level.direction == "long") == (bias == "up"):
            kept.append(_tag(level, "htf_bias"))

    return kept


def volume_node(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    *,
    window_bars: int = 20,
    tolerance_atr: float = 0.5,
    atr: pd.Series | None = None,
    num_bins: int = 24,
) -> list[TradeLevel]:
    """Keep only levels priced at a heavy-volume node -- within `tolerance_atr`
    of the POC of the profile over the `window_bars` ending at the level's bar.

    A level nobody traded much at is a line on a chart; a level where the
    session's volume actually clustered is where resting interest sits. The
    profile is built from the trailing window only, so it contains nothing
    from after the level was detected.

    Deliberately not `price_action.add_confluences`, which tags a level when
    *another detector* fires nearby -- that measures setups agreeing with each
    other, a different (also useful) question from whether volume agrees.
    """
    from market_lab.core.indicators import atr as compute_atr

    atr = compute_atr(df) if atr is None else atr
    idx_of = {date: i for i, date in enumerate(df.index)}

    kept: list[TradeLevel] = []
    for level in levels:
        end_i = idx_of.get(level.timestamp)
        if end_i is None or end_i < window_bars - 1:
            continue

        bar_atr = atr.iloc[end_i]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue

        profile = profile_over_window(
            df, df.index[end_i - window_bars + 1], df.index[end_i], num_bins=num_bins
        )
        if profile is None:
            continue

        if abs(level.price - profile.poc_price) <= tolerance_atr * bar_atr:
            kept.append(_tag(level, "volume_node"))

    return kept


def session_time(
    df: pd.DataFrame,
    levels: list[TradeLevel],
    *,
    skip_open_bars: int = 1,
    skip_close_bars: int = 1,
) -> list[TradeLevel]:
    """Drop levels detected at the very start or very end of a session.

    The first bars are the opening auction -- wide spreads, no established
    range -- and a level found in the last bars has no session left to work
    in, which under `flat_at_session_close` means it gets closed at the bell
    almost immediately. Intraday horizons only; on daily bars every session is
    one bar and this would drop everything, so it returns the levels unchanged
    there instead.
    """
    sessions = split_into_sessions(df)
    if all(len(s.df) <= 1 for s in sessions):
        return list(levels)

    tradeable: set = set()
    for session in sessions:
        index = session.df.index
        upper = len(index) - skip_close_bars
        if upper <= skip_open_bars:
            continue
        tradeable.update(index[skip_open_bars:upper])

    return [_tag(level, "session_time") for level in levels if level.timestamp in tradeable]


FILTERS = {
    "pd_zone": pd_zone,
    "trend_matrix": trend_matrix,
    "htf_bias": htf_bias,
    "volume_node": volume_node,
    "session_time": session_time,
}

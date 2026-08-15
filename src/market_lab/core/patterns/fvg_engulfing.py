"""Quantification helpers for FVG and engulfing patterns."""

from __future__ import annotations

import numpy as np
import pandas as pd

from market_lab.core.pd_array import find_fair_value_gaps


def quantify_fvg_and_engulfing(
    open_price: pd.Series,
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    atr_period: int = 14,
    max_body_ratio: float = 5.0,
) -> pd.DataFrame:
    """Compute directional strength values for FVG and engulfing setups.

    Output columns include:
    - bullish_fvg_value, bearish_fvg_value
    - bullish_engulf_value, bearish_engulf_value
    - bullish_score, bearish_score, net_score

    Values are normalized by ATR, so thresholds are portable across symbols.
    """
    if atr_period <= 0:
        raise ValueError("atr_period must be > 0")
    if max_body_ratio <= 0:
        raise ValueError("max_body_ratio must be > 0")

    df = pd.DataFrame(
        {
            "open": open_price.astype(float),
            "high": high.astype(float),
            "low": low.astype(float),
            "close": close.astype(float),
        }
    )

    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1 / atr_period, adjust=False).mean().replace(0, np.nan)

    # Gap detection itself now comes from the canonical `core.pd_array`
    # detector rather than a second inline `low - high.shift(2)` check --
    # `gap.formed_at` is the *middle* of the 3-candle window, so the bar this
    # module scores the gap on (the one whose low/high completed it, i.e.
    # `df["low"] - df["high"].shift(2)`'s own indexing) is one position later.
    bullish_fvg_value = pd.Series(0.0, index=df.index)
    bearish_fvg_value = pd.Series(0.0, index=df.index)
    position_of = {date: i for i, date in enumerate(df.index)}
    # find_fair_value_gaps defaults to the most recent 15 gaps per side (a
    # chart-display limit) -- this needs every gap across the whole series.
    for gap in find_fair_value_gaps(df, max_gaps_per_side=len(df)):
        mid_pos = position_of.get(gap.formed_at)
        if mid_pos is None or mid_pos + 1 >= len(df):
            continue
        complete_pos = mid_pos + 1
        bar_atr = atr.iloc[complete_pos]
        if pd.isna(bar_atr) or bar_atr <= 0:
            continue
        value = (gap.top - gap.bottom) / bar_atr
        if gap.type == "bullish":
            bullish_fvg_value.iloc[complete_pos] = value
        else:
            bearish_fvg_value.iloc[complete_pos] = value

    prev_open = df["open"].shift(1)
    prev_body = (df["close"].shift(1) - prev_open).abs().replace(0, np.nan)
    curr_body = (df["close"] - df["open"]).abs()

    bullish_engulf = (
        (df["close"] > df["open"])
        & (df["close"].shift(1) < prev_open)
        & (df["open"] < df["close"].shift(1))
        & (df["close"] > prev_open)
    )
    bearish_engulf = (
        (df["close"] < df["open"])
        & (df["close"].shift(1) > prev_open)
        & (df["open"] > df["close"].shift(1))
        & (df["close"] < prev_open)
    )

    body_ratio = (curr_body / prev_body).clip(lower=0, upper=max_body_ratio).fillna(0.0)
    body_atr = (curr_body / atr).fillna(0.0)

    bullish_engulf_value = (bullish_engulf.astype(float) * body_ratio * body_atr).fillna(0.0)
    bearish_engulf_value = (bearish_engulf.astype(float) * body_ratio * body_atr).fillna(0.0)

    bullish_score = bullish_fvg_value + bullish_engulf_value
    bearish_score = bearish_fvg_value + bearish_engulf_value

    out = pd.DataFrame(index=df.index)
    out["atr"] = atr
    out["bullish_fvg_value"] = bullish_fvg_value
    out["bearish_fvg_value"] = bearish_fvg_value
    out["bullish_engulf_value"] = bullish_engulf_value
    out["bearish_engulf_value"] = bearish_engulf_value
    out["bullish_score"] = bullish_score
    out["bearish_score"] = bearish_score
    out["net_score"] = bullish_score - bearish_score
    return out.fillna(0.0)

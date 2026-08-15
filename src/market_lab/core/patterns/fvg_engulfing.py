"""Quantification helpers for FVG and engulfing patterns."""

from __future__ import annotations

import numpy as np
import pandas as pd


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

    c0_high = df["high"].shift(2)
    c0_low = df["low"].shift(2)

    bullish_gap = (df["low"] - c0_high).clip(lower=0)
    bearish_gap = (c0_low - df["high"]).clip(lower=0)

    bullish_fvg_value = (bullish_gap / atr).fillna(0.0)
    bearish_fvg_value = (bearish_gap / atr).fillna(0.0)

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

"""Causal OHLCV-only signals available at the end of each completed bar."""

from __future__ import annotations

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr, ema, macd, rsi


FEATURE_COLUMNS = (
    "ret_1", "ret_3", "ret_5", "range_pct", "body_pct", "volume_rel20",
    "atr_pct", "rsi14", "ema_spread", "macd_hist",
)


def make_price_features(df: pd.DataFrame) -> pd.DataFrame:
    """Extract numeric trailing features, aligned to the input bar index.

    Ratios are fractional (not percentage points). ``ema_spread`` uses
    EMA(12)-EMA(26), and MACD histogram uses (12,26,9); each is normalized by
    current close. ``volume_rel20`` includes the current bar. Warm-up periods
    and zero trailing mean volume produce NaN, never infinity.
    """
    if not df.index.is_unique or not df.index.is_monotonic_increasing:
        raise ValueError("bar index must be unique and strictly increasing")
    columns = {}
    for col in df.columns:
        if isinstance(col, str) and col.lower() in {"open", "high", "low", "close", "volume"}:
            key = col.lower()
            if key in columns:
                raise ValueError(f"ambiguous {key} column")
            columns[key] = col
    cleaned = pd.DataFrame(index=df.index)
    for name in ("open", "high", "low", "close", "volume"):
        if name not in columns:
            raise ValueError(f"missing {name} column")
        values = pd.to_numeric(df[columns[name]], errors="coerce")
        minimum = 0 if name == "volume" else 1
        invalid = (values < 0 if minimum == 0 else values <= 0)
        if not np.isfinite(values.to_numpy(dtype=float)).all() or invalid.any():
            raise ValueError(f"{name} must contain finite {'nonnegative' if name == 'volume' else 'positive'} values")
        cleaned[name] = values.astype(float)

    if cleaned.empty:
        return pd.DataFrame(index=df.index, columns=list(FEATURE_COLUMNS), dtype=float)

    close, open_, high, low, volume = (cleaned[name] for name in ("close", "open", "high", "low", "volume"))
    out = pd.DataFrame(index=df.index)
    for period in (1, 3, 5):
        out[f"ret_{period}"] = close / close.shift(period) - 1
    out["range_pct"] = (high - low) / close
    out["body_pct"] = (close - open_) / open_
    avg_volume = volume.rolling(20, min_periods=20).mean().replace(0, np.nan)
    out["volume_rel20"] = volume / avg_volume
    out["atr_pct"] = atr(cleaned) / close
    out["rsi14"] = rsi(close, window=14)
    out["ema_spread"] = (ema(close, 12) - ema(close, 26)) / close
    out["macd_hist"] = macd(close)["histogram"] / close
    return out[list(FEATURE_COLUMNS)]

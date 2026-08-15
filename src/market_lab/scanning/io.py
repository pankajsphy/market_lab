"""OHLCV data loading: normalizes CSV exports (Dukascopy/HistData/MT4/etc.)
into the open/high/low/close/volume-DataFrame-indexed-by-date shape that
`market_lab.core`'s indicators/structure/pd_array/volume_profile functions
already expect (the same shape `MoomooClient.get_historical_klines()`
returns) -- so every reused function works unmodified regardless of where
the OHLCV data actually came from.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

_COLUMN_ALIASES = {
    "open": "open",
    "o": "open",
    "high": "high",
    "h": "high",
    "low": "low",
    "l": "low",
    "close": "close",
    "c": "close",
    "last": "close",
    "volume": "volume",
    "vol": "volume",
    "tickvol": "volume",
    "tick_volume": "volume",
}

_TIME_ALIASES = {
    "date",
    "datetime",
    "time",
    "timestamp",
    "gmt time",
    "local time",
}


def load_ohlcv_csv(path: str | Path, resample: str | None = None) -> pd.DataFrame:
    """Load an OHLCV CSV into the shape `market_lab.core` expects.

    Args:
        path: path to a CSV with some timestamp column (any of the names in
            `_TIME_ALIASES`, case-insensitive) plus open/high/low/close and
            optionally volume (any of the names in `_COLUMN_ALIASES`,
            case-insensitive; volume defaults to 0 if the source has none --
            common for pure-forex spot exports).
        resample: optional pandas offset alias (e.g. "30min", "4h", "1D") to
            downsample finer source data into the coarser timeframe the
            book's strategies are usually analyzed on. Skipped if None.

    Returns:
        DataFrame with columns 'open', 'high', 'low', 'close', 'volume',
        a DatetimeIndex sorted ascending, and no duplicate timestamps.
    """
    raw = pd.read_csv(path)
    raw.columns = [str(c).strip() for c in raw.columns]

    lower_to_actual = {c.lower(): c for c in raw.columns}
    time_col = next((lower_to_actual[c] for c in _TIME_ALIASES if c in lower_to_actual), None)
    if time_col is None:
        raise ValueError(
            f"{path}: couldn't find a timestamp column (looked for {sorted(_TIME_ALIASES)}, "
            f"got columns {list(raw.columns)})"
        )

    rename = {}
    for col in raw.columns:
        target = _COLUMN_ALIASES.get(col.lower())
        if target:
            rename[col] = target
    df = raw.rename(columns=rename)

    missing = {"open", "high", "low", "close"} - set(df.columns)
    if missing:
        raise ValueError(f"{path}: missing required column(s) {sorted(missing)} after normalization")
    if "volume" not in df.columns:
        df["volume"] = 0.0

    df.index = pd.to_datetime(df[time_col])
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = df[~df.index.duplicated(keep="last")].sort_index()

    if resample:
        df = resample_ohlcv(df, resample)

    return df


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Downsample an OHLCV DataFrame to a coarser bar size (e.g. 1min source
    data resampled to "30min", "4h", or "1D") using standard OHLC-aggregation
    rules. Bars with no source data in them are dropped rather than
    forward-filled.
    """
    agg = df.resample(rule).agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    })
    return agg.dropna(subset=["open"])

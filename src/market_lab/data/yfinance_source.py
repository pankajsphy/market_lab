"""Yahoo Finance OHLCV source -- the single yfinance entrypoint for market_lab.

Merges what were three independent yfinance call sites across the three
repos being consolidated here: `finance/trading_strategies/data/utils.py`'s
`fetch_ohlcv`, the `.claude/skills/multi-timeframe-volume-profile` skill's
fetch script (timezone auto-detection by exchange suffix, 4h-via-resampling
since yfinance has no native 4h interval), and ad-hoc pulls elsewhere in
`finance/asx`.

Returns lowercase open/high/low/close/volume columns -- the same shape
`vp_playbook.scanning.io` and `market_lab.data.moomoo_client` already use --
rather than yfinance's own Open/High/Low/Close, so every OHLCV source in
this package is interchangeable regardless of where the data came from.
"""

from __future__ import annotations

import pandas as pd
import pytz
import yfinance as yf

DEFAULT_TZ = pytz.timezone("America/New_York")


def default_timezone(symbol: str) -> pytz.BaseTzInfo:
    """Best-effort timezone guess from the ticker's exchange suffix.

    Only US (bare ticker) and ASX (`.AX`) are auto-detected -- pass `tz`
    explicitly to `fetch_ohlcv` for any other exchange.
    """
    if symbol.upper().endswith(".AX"):
        return pytz.timezone("Australia/Sydney")
    return DEFAULT_TZ


def fetch_ohlcv(
    symbol: str,
    start: str,
    end: str,
    interval: str = "1d",
    tz: pytz.BaseTzInfo | None = None,
) -> pd.DataFrame:
    """Download OHLCV bars from Yahoo Finance.

    Args:
        symbol: e.g. "AAPL", "KCN.AX".
        start/end: ISO date strings, e.g. "2026-05-01"/"2026-06-25".
        interval: any yfinance-native interval (1m/5m/15m/30m/60m/90m/1d/...).
            No native "4h" -- fetch "60m" and pass the result through
            `resample_ohlcv(df, "4h")`.
        tz: target timezone for the DatetimeIndex; auto-detected from
            `symbol` via `default_timezone` if not given.

    Returns:
        DataFrame with a tz-aware DatetimeIndex and columns
        open/high/low/close/volume, or empty if yfinance returned nothing.
    """
    tz = tz or default_timezone(symbol)
    # Pin adjusted OHLCV rather than relying on yfinance's version-dependent
    # default. Forecast labels must not mix pre/post-split price bases.
    df = yf.download(symbol, start=start, end=end, interval=interval, progress=False, auto_adjust=True)
    if df.empty:
        return df

    # Flatten MultiIndex columns produced by recent yfinance versions.
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]
    df.columns = [str(c).lower() for c in df.columns]

    # yfinance returns UTC-aware intraday timestamps; convert to the target
    # timezone (localize only as a defensive fallback for a naive index).
    df.index = df.index.tz_localize(tz) if df.index.tz is None else df.index.tz_convert(tz)
    return df[["open", "high", "low", "close", "volume"]]


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Downsample OHLCV bars to a coarser bar size (e.g. yfinance's "60m"
    resampled to "4h", since there's no native 4h interval).
    """
    agg = df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    return agg.dropna(subset=["open"])

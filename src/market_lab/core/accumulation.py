"""Accumulation and distribution, read from completed daily bars.

Brought in from a standalone ASX research script (the history is in
docs/accumulation.md). What it measures, all on daily OHLCV:

- close location value (CLV): where the close sat in the day's range, +1 at
  the high and -1 at the low;
- Chaikin money flow (CMF): CLV-weighted volume over total volume, rolling;
- up/down volume ratio: volume on days that closed above the prior close over
  volume on days that closed below it;
- volume contraction: short average volume over long average volume;
- relative return against a benchmark over the same window.

Two corrections to the script it came from, both found by running it:

- **An unfinished session is not a session.** The script read whatever the
  latest bar was; at 2:31 pm Sydney that was a half-day, so its close, CLV
  and volume described the morning. `completed_sessions` drops a bar whose
  market has not closed yet.
- **"20-day" means 20 sessions of change**, which is `shift(20)`; the script
  compared with `iloc[-20]`, 19 sessions back.

Its up/down volume used close against *open* (the candle's colour); this uses
close against the *previous* close, which is what up/down volume means
everywhere else and does not call a gap-down day that recovered intraday "up".

Not carried over: the 5-minute closing-auction volume share (yfinance's
intraday volumes do not reconcile with its daily volumes, by 3-5M shares a day
on LTR, so the share is not measurable from that source) and the rule-based
"diagnostic read", whose thresholds were never tested. Each reading here comes
with its percentile within the stock's own past year instead, which says how
unusual today is without claiming what it predicts.
"""

from __future__ import annotations

from datetime import datetime, time

import numpy as np
import pandas as pd

# When the last bar of a day is final. ASX: continuous trading ends 16:00 and
# the closing single price auction matches at a random time 16:10-16:12.
# US: the 16:00 close.
_CLOSE = {
    "AU": ("Australia/Sydney", time(16, 15)),
    "US": ("America/New_York", time(16, 0)),
}


def market(symbol: str) -> str:
    return "AU" if symbol.upper().endswith(".AX") or symbol.upper().startswith("AU.") else "US"


def completed_sessions(df: pd.DataFrame, symbol: str, *, now: datetime | None = None) -> pd.DataFrame:
    """`df` without a final daily bar whose session has not closed yet.

    Bars may be indexed tz-aware (ASX, from yfinance) or naive in exchange time
    (US, from OpenD); either way the bar's calendar date is read in the
    exchange's own zone.
    """
    if df.empty:
        return df
    zone, close = _CLOSE[market(symbol)]
    local_now = (pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC"))
    local_now = (local_now.tz_localize("UTC") if local_now.tzinfo is None else local_now).tz_convert(zone)
    last = pd.Timestamp(df.index[-1])
    last_day = (last.tz_convert(zone) if last.tzinfo is not None else last).date()
    if last_day > local_now.date() or (last_day == local_now.date() and local_now.time() < close):
        return df.iloc[:-1]
    return df


def clv(df: pd.DataFrame) -> pd.Series:
    """Close location value: ((close - low) - (high - close)) / (high - low).

    0 on a day with no range, where the close's location is undefined.
    """
    span = (df["high"] - df["low"]).replace(0, np.nan)
    return (((df["close"] - df["low"]) - (df["high"] - df["close"])) / span).fillna(0.0)


def chaikin_money_flow(df: pd.DataFrame, window: int = 20) -> pd.Series:
    volume = df["volume"].rolling(window, min_periods=window).sum()
    flow = (clv(df) * df["volume"]).rolling(window, min_periods=window).sum()
    return flow / volume.replace(0, np.nan)


def up_down_volume_ratio(df: pd.DataFrame, window: int = 20) -> pd.Series:
    change = df["close"].diff()
    up = df["volume"].where(change > 0, 0.0).rolling(window, min_periods=window).sum()
    down = df["volume"].where(change < 0, 0.0).rolling(window, min_periods=window).sum()
    return up / down.replace(0, np.nan)


def volume_contraction(df: pd.DataFrame, short: int = 5, long: int = 20) -> pd.Series:
    return (df["volume"].rolling(short, min_periods=short).mean()
            / df["volume"].rolling(long, min_periods=long).mean().replace(0, np.nan))


def window_return(close: pd.Series, window: int = 20) -> pd.Series:
    return close / close.shift(window) - 1


def _by_date(series: pd.Series) -> pd.Series:
    """Re-key a daily series by calendar date, so ASX (tz-aware) and index or
    ETF bars (another zone, or naive) line up on the trading day."""
    index = pd.DatetimeIndex(series.index)
    days = index if index.tz is None else index.tz_localize(None)   # wall-clock date in the bar's own zone
    return pd.Series(series.to_numpy(), index=days.normalize()).groupby(level=0).last()


def relative_return(close: pd.Series, benchmark: pd.Series, window: int = 20) -> pd.DataFrame:
    """Stock and benchmark `window`-session returns on their shared trading days, and the spread."""
    both = pd.concat({"stock": _by_date(close), "benchmark": _by_date(benchmark)}, axis=1).dropna()
    out = pd.DataFrame({"stock": window_return(both["stock"], window),
                        "benchmark": window_return(both["benchmark"], window)})
    out["spread"] = out["stock"] - out["benchmark"]
    return out


def _percentile(series: pd.Series, lookback: int) -> float | None:
    """Where the latest value sits among the previous `lookback` values, 0-100."""
    clean = series.dropna()
    if len(clean) < 30:
        return None
    latest, past = clean.iloc[-1], clean.iloc[-lookback - 1:-1]
    return round(float((past < latest).mean() * 100), 1)


def _num(value) -> float | None:
    return None if value is None or not np.isfinite(value) else float(value)


def read(df: pd.DataFrame, benchmark: pd.DataFrame | None = None, *, window: int = 20,
         lookback: int = 252) -> dict:
    """The latest completed session's readings, each with its own one-year percentile.

    `df` and `benchmark` are completed daily bars with lowercase OHLCV columns.
    """
    if len(df) < window + 1:
        raise ValueError(f"need at least {window + 1} completed sessions, have {len(df)}")
    series = {
        "clv": clv(df),
        "cmf": chaikin_money_flow(df, window),
        "up_down_volume": up_down_volume_ratio(df, window),
        "volume_contraction": volume_contraction(df, 5, window),
        "stock_return": window_return(df["close"], window),
    }
    if benchmark is not None and not benchmark.empty:
        rel = relative_return(df["close"], benchmark["close"], window)
        series["benchmark_return"] = rel["benchmark"]
        series["relative_return"] = rel["spread"]
    latest = df.iloc[-1]
    readings = {
        name: {"value": _num(values.dropna().iloc[-1]) if values.notna().any() else None,
               "percentile": _percentile(values, lookback)}
        for name, values in series.items()
    }
    return {
        "session": pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d"),
        "close": float(latest["close"]),
        "volume": float(latest["volume"]),
        "window": window,
        "sessions": len(df),
        "readings": readings,
    }

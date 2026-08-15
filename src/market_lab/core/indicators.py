"""Simple technical indicator helpers used by analyze.py.

These operate on a pandas DataFrame with a 'close' column (and optionally
'high'/'low'/'volume'), such as the ones returned by
MoomooClient.get_historical_klines().
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


def sma(series: pd.Series, window: int) -> pd.Series:
    """Simple moving average."""
    return series.rolling(window=window, min_periods=window).mean()


def ema(series: pd.Series, span: int) -> pd.Series:
    """Exponential moving average."""
    return series.ewm(span=span, adjust=False).mean()


def rsi(series: pd.Series, window: int = 14) -> pd.Series:
    """Relative Strength Index (Wilder's smoothing)."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))
    # Where avg_loss is 0 and avg_gain > 0, RSI is 100.
    result = result.where(avg_loss != 0, 100.0)
    return result


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    """MACD: fast EMA minus slow EMA, plus a signal line and histogram.

    Returns a DataFrame (same index as `series`) with columns:
        'macd'      — fast EMA - slow EMA
        'signal'    — EMA of the macd line
        'histogram' — macd - signal
    """
    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = ema(macd_line, signal)
    histogram = macd_line - signal_line
    return pd.DataFrame({"macd": macd_line, "signal": signal_line, "histogram": histogram})


def atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
    """Average True Range (Wilder's smoothing) -- a volatility measure used
    to size Stop-loss/Profit Target distances relative to how much an
    instrument typically moves per bar.

    True range for a bar is the largest of: high-low, |high - prev_close|,
    |low - prev_close|; the first bar (no prev_close) falls back to
    high-low. ATR is the Wilder-smoothed (alpha=1/window) rolling mean of
    true range, matching `rsi`'s smoothing convention in this module.

    Args:
        df: DataFrame with 'high', 'low', 'close' columns.
        window: smoothing period (default 14, the standard ATR length).

    Returns:
        Series aligned to df.index; NaN for the first `window` bars.
    """
    prev_close = df["close"].shift(1)
    true_range = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    true_range.iloc[0] = (df["high"] - df["low"]).iloc[0]

    return true_range.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


def anchored_vwap(df: pd.DataFrame, anchor=None) -> pd.Series:
    """Volume-Weighted Average Price, accumulated from `anchor` onward.

    At each bar, VWAP is the running average of typical price
    `(high + low + close) / 3` weighted by volume, accumulated from the
    anchor bar through that bar -- the same anchored-window idea as
    volume_profile.py's Point of Control, just expressed as a running
    average instead of a histogram.

    Args:
        df: DataFrame with 'high', 'low', 'close', 'volume' columns.
        anchor: a label to start accumulating from (e.g. a swing low, an
            earnings date, a session open) -- passed straight to
            `df.loc[anchor:]`, so it doesn't need to exactly match an index
            entry (any date on/after a gap works for a DatetimeIndex).
            Defaults to `df.index[0]`, i.e. VWAP over the whole window.

    Returns:
        Series aligned to df.index; NaN before the anchor. This is a
        cumulative VWAP, not a daily-session-reset VWAP -- for the
        conventional intraday VWAP that resets each trading day, call this
        once per session (slice `df` to that session's bars first).
    """
    if anchor is None:
        anchor = df.index[0]

    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    windowed_volume = df["volume"].loc[anchor:]
    windowed_pv = typical_price.loc[anchor:] * windowed_volume

    result = pd.Series(np.nan, index=df.index)
    result.loc[anchor:] = windowed_pv.cumsum() / windowed_volume.cumsum()
    return result


def vwap(df: pd.DataFrame) -> pd.Series:
    """VWAP accumulated from the start of `df` -- a convenience call to
    `anchored_vwap` for the common "VWAP over the whole window" case. See
    `anchored_vwap`'s docstring for the daily-session-reset caveat.
    """
    return anchored_vwap(df, anchor=df.index[0])


def anchored_vwap_bands(df: pd.DataFrame, anchor=None, k1: float = 1.0, k2: float = 2.0) -> pd.DataFrame:
    """VWAP plus cumulative volume-weighted standard-deviation bands,
    anchored from `anchor` onward -- same anchoring semantics as
    `anchored_vwap` (delegates to it for the 'vwap' column, so it shares
    that function's daily-session-reset caveat).

    At each bar, the cumulative variance of typical price around VWAP is
    `cumsum(volume * typical_price**2) / cumsum(volume) - vwap**2` (the
    standard "E[X^2] - E[X]^2" identity for a volume-weighted mean),
    clipped at 0 before the square root to absorb float rounding noise on
    a flat/zero-volume window.

    Args:
        df: DataFrame with 'high', 'low', 'close', 'volume' columns.
        anchor: see `anchored_vwap`. Defaults to `df.index[0]`.
        k1/k2: standard-deviation multiples for the inner/outer bands
            (default 1 and 2).

    Returns:
        DataFrame aligned to df.index (NaN before the anchor) with columns
        'vwap', 'std', 'upper_1', 'lower_1', 'upper_2', 'lower_2'. The
        column names are fixed regardless of the actual k1/k2 passed.
    """
    if anchor is None:
        anchor = df.index[0]

    vwap_series = anchored_vwap(df, anchor=anchor)

    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    windowed_volume = df["volume"].loc[anchor:]
    windowed_pv2 = (typical_price.loc[anchor:] ** 2) * windowed_volume

    variance = pd.Series(np.nan, index=df.index)
    variance.loc[anchor:] = windowed_pv2.cumsum() / windowed_volume.cumsum() - vwap_series.loc[anchor:] ** 2
    std = variance.clip(lower=0) ** 0.5

    return pd.DataFrame({
        "vwap": vwap_series,
        "std": std,
        "upper_1": vwap_series + k1 * std,
        "lower_1": vwap_series - k1 * std,
        "upper_2": vwap_series + k2 * std,
        "lower_2": vwap_series - k2 * std,
    })


def daily_returns(series: pd.Series) -> pd.Series:
    """Simple daily percentage returns."""
    return series.pct_change()


def annualized_volatility(returns: pd.Series, periods_per_year: int = 252) -> float:
    """Annualized volatility (std dev of returns scaled by sqrt(periods_per_year))."""
    return float(returns.std(ddof=0) * np.sqrt(periods_per_year))


def max_drawdown(series: pd.Series) -> float:
    """Maximum peak-to-trough decline, expressed as a negative fraction (e.g. -0.23)."""
    running_max = series.cummax()
    drawdown = series / running_max - 1.0
    return float(drawdown.min())


@dataclass(kw_only=True)
class SummaryStats:
    start_date: object | None
    end_date: object | None
    start_price: float
    end_price: float
    total_return_pct: float
    annualized_volatility_pct: float
    max_drawdown_pct: float
    avg_daily_volume: float | None


def summary_stats(df: pd.DataFrame, close_col: str = "close") -> SummaryStats:
    """Compute headline stats for a price series."""
    closes = df[close_col]
    rets = daily_returns(closes)

    return SummaryStats(
        start_date=df.index.min() if df.index.name else None,
        end_date=df.index.max() if df.index.name else None,
        start_price=float(closes.iloc[0]),
        end_price=float(closes.iloc[-1]),
        total_return_pct=float((closes.iloc[-1] / closes.iloc[0] - 1) * 100),
        annualized_volatility_pct=annualized_volatility(rets) * 100,
        max_drawdown_pct=max_drawdown(closes) * 100,
        avg_daily_volume=float(df["volume"].mean()) if "volume" in df else None,
    )

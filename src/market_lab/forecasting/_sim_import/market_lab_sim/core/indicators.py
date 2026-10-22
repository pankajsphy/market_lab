"""Selected causal indicators imported from market_lab; see REUSE.md."""
from __future__ import annotations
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
    result = result.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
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

def stochastic(df: pd.DataFrame, k: int = 14, d: int = 3) -> pd.DataFrame:
    """Stochastic oscillator: where the close sits in its recent range.

    Returns a DataFrame with columns:
        'k' -- the raw %K, 0..100, where 100 is the top of the `k`-bar range
        'd' -- %D, a `d`-bar mean of %K

    A flat range makes %K undefined rather than infinite -- a series that
    never moved has no position within itself -- so those bars are NaN, not
    50.
    """
    low = df["low"].rolling(k, min_periods=k).min()
    high = df["high"].rolling(k, min_periods=k).max()
    span = (high - low).replace(0, np.nan)
    percent_k = (df["close"] - low) / span * 100.0
    return pd.DataFrame({"k": percent_k, "d": percent_k.rolling(d, min_periods=d).mean()})

def mfi(df: pd.DataFrame, window: int = 14) -> pd.Series:
    """Money Flow Index: RSI weighted by the money changing hands, 0..100.

    Same shape as RSI -- the ratio of up-moves to down-moves over a window --
    but each move is weighted by its bar's typical price times volume rather
    than counted equally. That is the point: it catches the case where price
    keeps climbing on progressively less money, which RSI cannot see.
    """
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    flow = typical * df["volume"]
    rising = typical.diff() > 0
    falling = typical.diff() < 0

    positive = flow.where(rising, 0.0).rolling(window, min_periods=window).sum()
    negative = flow.where(falling, 0.0).rolling(window, min_periods=window).sum()

    ratio = positive / negative.replace(0, np.nan)
    result = 100 - (100 / (1 + ratio))
    # No down-flow at all in the window means every move was up: 100, the
    # same convention `rsi` above uses for a zero average loss.
    return result.where(negative != 0, 100.0).mask((negative == 0) & (positive == 0), 50.0).rename("mfi")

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

def volume_ratio(df: pd.DataFrame, window: int = 20) -> pd.Series:
    """A bar's volume relative to its own trailing rolling average --
    1.0 means average volume, 2.0 means double the recent average, etc.

    Unlike `volume_profile.py`'s Point of Control (a *spatial* average --
    volume per price bin), this is a *time* average -- volume per bar over
    the trailing `window` bars. Used to flag "volume strength" behind a
    setup (e.g. an order block formed on unusually heavy volume).

    Args:
        df: DataFrame with a 'volume' column.
        window: trailing lookback in bars (default 20).

    Returns:
        Series aligned to df.index; NaN for the first `window` bars.
    """
    avg_volume = df["volume"].rolling(window=window, min_periods=window).mean()
    return df["volume"] / avg_volume

def bollinger_bands(series: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    """Standard Bollinger Bands: an SMA midline +/- `num_std` rolling
    standard deviations. Defaults (20-period, 2 std) match the original
    Bollinger convention and every other charting platform.
    """
    mid = sma(series, window)
    std = series.rolling(window=window, min_periods=window).std()
    out = pd.DataFrame(index=series.index)
    out["mid"] = mid
    out["upper"] = mid + num_std * std
    out["lower"] = mid - num_std * std
    return out

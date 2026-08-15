"""
utils.py – Data fetching and OHLCV normalisation utilities.
"""

from __future__ import annotations

import pandas as pd
import yfinance as yf
import pytz


_ET = pytz.timezone("America/New_York")


def fetch_ohlcv(
    symbol: str,
    start: str,
    end: str,
    interval: str = "5m",
    tz: pytz.BaseTzInfo = _ET,
) -> pd.DataFrame:
    """
    Download OHLCV bars from Yahoo Finance and convert to the requested
    timezone.  MultiIndex columns (yfinance ≥ 0.2) are flattened to plain
    OHLCV names automatically.

    Parameters
    ----------
    symbol   : Ticker string, e.g. "AAPL".
    start    : ISO date string, e.g. "2026-05-01".
    end      : ISO date string, e.g. "2026-06-25".
    interval : Bar interval accepted by yfinance, default "5m".
    tz       : Target timezone for the DatetimeIndex.

    Returns
    -------
    pd.DataFrame with DatetimeIndex and columns Open/High/Low/Close/Volume.
    """
    df = yf.download(symbol, start=start, end=end, interval=interval, progress=False)
    if df.empty:
        return df

    # Flatten MultiIndex columns produced by recent yfinance versions.
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]

    # Normalise timezone.
    if df.index.tz is None:
        df.index = df.index.tz_localize(tz)
    else:
        df.index = df.index.tz_convert(tz)

    return df


def summarise_trades(trades_df: pd.DataFrame) -> dict:
    """
    Compute standard backtest metrics from a trades DataFrame.

    Expected column: 'pnl'.

    Returns a dict with keys:
        n_trades, total_pnl, win_rate, profit_factor, max_drawdown
    """
    if trades_df.empty:
        return dict(n_trades=0, total_pnl=0.0, win_rate=0.0, profit_factor=0.0, max_drawdown=0.0)

    pnl = trades_df["pnl"]
    wins = pnl[pnl > 0].sum()
    losses = -pnl[pnl < 0].sum()
    equity = pnl.cumsum()
    max_dd = float((equity - equity.cummax()).min())

    return dict(
        n_trades=int(len(pnl)),
        total_pnl=round(float(pnl.sum()), 4),
        win_rate=round(float((pnl > 0).mean() * 100), 1),
        profit_factor=round(float(wins / losses) if losses > 0 else float("inf"), 2),
        max_drawdown=round(max_dd, 4),
    )

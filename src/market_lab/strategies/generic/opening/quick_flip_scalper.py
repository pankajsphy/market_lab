"""
quick_flip_scalper.py – Quick Flip Scalper intraday strategy.

Trades liquidity-fueled reversals within the first 90 minutes of the US session.

Algorithm
---------
1. Define "Box": the 9:30–9:45 ET 15-minute candle (opening range).
2. Validate box: range must be ≥ 25% of 14-day ATR (manipulation check).
3. Determine bias: bullish if close > open, else bearish.
4. Scan 9:45–11:00 ET using 5-minute bars for candlestick reversals:
   - Bullish box: short entry on bearish reversal (inverted hammer or bearish engulfing) 
     when price probes above box_high.
   - Bearish box: long entry on bullish reversal (hammer or bullish engulfing)
     when price probes below box_low.
5. Entry: next 5-min bar open after signal.
6. Stop: the reversal candle's extreme (high for short, low for long).
7. Target: opposite box boundary.
8. Manage until stop/target/EOD (4:00 PM ET).

Notes
-----
- Works only on intraday data (5-min, 1-min bars).
- Requires both 1-min OHLCV and daily OHLCV (for ATR).
- All times are US/Eastern.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time, datetime, timedelta
from typing import Any

import pandas as pd
import numpy as np

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord
from market_lab.strategies.generic_data_legacy.utils import fetch_ohlcv


# ---------------------------------------------------------------------------
# Configuration dataclass
# ---------------------------------------------------------------------------

@dataclass
class QuickFlipScalperConfig(StrategyConfig):
    """
    Configuration for the Quick Flip Scalper strategy.

    Inherits from StrategyConfig:
        take_profit_multiple : float = 2.0  (unused; target is fixed at opposite box boundary)
        stop_loss_at_box     : bool  = True  (unused; stop is at reversal candle extreme)
    """
    # Timing
    market_open: time = time(9, 30)
    market_close: time = time(16, 0)
    trade_cutoff: time = time(11, 0)   # 90 min after open

    # Liquidity filter
    atr_lookback: int = 14
    manipulation_threshold: float = 0.25  # 25% of ATR


# ---------------------------------------------------------------------------
# Strategy class
# ---------------------------------------------------------------------------

class QuickFlipScalperStrategy(Strategy):
    """
    Quick Flip Scalper: intraday reversal strategy around the opening range.

    Uses 1-minute intraday data resampled into 15-min (box) and 5-min
    (entry scan) candles. Requires daily data for ATR calculation.

    Usage
    -----
    strategy = QuickFlipScalperStrategy(QuickFlipScalperConfig())
    engine   = BacktestEngine(BacktestConfig(symbols=["SPY"], ..., interval="1m"))
    result   = engine.run(strategy)
    """

    def __init__(self, config: QuickFlipScalperConfig | None = None) -> None:
        super().__init__(config or QuickFlipScalperConfig())

    @property
    def cfg(self) -> QuickFlipScalperConfig:
        return self.config  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Full-series signal generation
    # ------------------------------------------------------------------

    def generate_signals_full(
        self,
        symbol: str,
        df: pd.DataFrame,
    ) -> list[TradeRecord]:
        """
        Process intraday bars (1-min or 5-min) and return all completed trades.

        Note: BacktestEngine calls this once per symbol, so we process the
        entire date range at once. The strategy internally filters by market hours.

        Parameters
        ----------
        symbol : Ticker string.
        df     : OHLCV DataFrame with DatetimeIndex (must be intraday: 1m or 5m).
        """
        cfg = self.cfg

        # Handle None or empty data
        if df is None or df.empty:
            return []

        # Flatten MultiIndex columns produced by recent yfinance versions.
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]

        df = df.sort_index().copy()

        # Validate: must be intraday data (check for < 5 bars per day)
        bars_per_day = len(df.groupby(df.index.date))
        if not bars_per_day or bars_per_day / len(df.index.unique().date) < 5:
            # Not intraday data, return empty
            return []

        # --- Fetch daily data for ATR ---
        # Extract date range from the intraday data
        min_date = df.index.min().date()
        max_date = df.index.max().date()
        daily_df = fetch_ohlcv(
            symbol,
            min_date.isoformat(),
            max_date.isoformat(),
            interval="1d",
            tz=df.index.tz or pd.Timestamp.now().tz,
        )
        if daily_df.empty:
            return []

        # Compute ATR
        atr_series = self._compute_atr(daily_df, cfg.atr_lookback)

        # Filter to market hours only
        df = self._filter_market_hours(df, cfg.market_open, cfg.market_close)
        if df.empty:
            return []

        # Resample to 15-min and 5-min
        box_bars = self._resample_ohlc(df, "15T")
        scan_bars = self._resample_ohlc(df, "5T")

        trades: list[TradeRecord] = []

        # Iterate over each trading day
        unique_dates = box_bars.index.normalize().unique()
        for date in unique_dates:
            # Get ATR for that date (use preceding day's ATR if available)
            atr_val = atr_series.get(date)
            if atr_val is None or np.isnan(atr_val):
                # Try previous trading day
                prev_date = date - timedelta(days=1)
                atr_val = atr_series.get(prev_date)
                if atr_val is None or np.isnan(atr_val):
                    continue

            # --- Define Box (9:30–9:45 ET) ---
            box_start = datetime.combine(date, cfg.market_open)
            box_end = box_start + timedelta(minutes=15)

            try:
                box_candles = box_bars.loc[box_start:box_end]
                if len(box_candles) == 0:
                    continue
                box_candle = box_candles.iloc[0]
            except (IndexError, KeyError):
                continue

            box_high = float(box_candle["High"])
            box_low = float(box_candle["Low"])
            box_open = float(box_candle["Open"])
            box_close = float(box_candle["Close"])
            box_range = box_high - box_low

            # --- Validate: Box range >= 25% of ATR (manipulation) ---
            if box_range < cfg.manipulation_threshold * atr_val:
                continue

            # Determine bias
            is_bullish_box = box_close > box_open

            # --- Scan 9:45–11:00 ET for entries ---
            scan_start = datetime.combine(date, cfg.market_open) + timedelta(minutes=15)
            scan_end = datetime.combine(date, cfg.trade_cutoff)

            try:
                scan_data = scan_bars.loc[scan_start:scan_end]
            except KeyError:
                scan_data = pd.DataFrame()

            if len(scan_data) < 2:
                continue

            entry_setup = None
            entry_idx = None

            for i in range(1, len(scan_data)):
                curr = scan_data.iloc[i]
                prev = scan_data.iloc[i - 1]

                curr_dict = {
                    "Open": float(curr["Open"]),
                    "High": float(curr["High"]),
                    "Low": float(curr["Low"]),
                    "Close": float(curr["Close"]),
                }
                prev_dict = {
                    "Open": float(prev["Open"]),
                    "High": float(prev["High"]),
                    "Low": float(prev["Low"]),
                    "Close": float(prev["Close"]),
                }

                # Bullish box → look for SHORT above box_high
                if is_bullish_box and curr_dict["High"] > box_high:
                    if (self._is_inverted_hammer(curr_dict) or
                            self._is_bearish_engulfing(prev_dict, curr_dict)):
                        entry_setup = {
                            "direction": "short",
                            "signal_time": scan_data.index[i],
                            "signal_close": curr_dict["Close"],
                            "stop": curr_dict["High"],
                            "target": box_low,
                        }
                        entry_idx = i
                        break

                # Bearish box → look for LONG below box_low
                elif not is_bullish_box and curr_dict["Low"] < box_low:
                    if (self._is_hammer(curr_dict) or
                            self._is_bullish_engulfing(prev_dict, curr_dict)):
                        entry_setup = {
                            "direction": "long",
                            "signal_time": scan_data.index[i],
                            "signal_close": curr_dict["Close"],
                            "stop": curr_dict["Low"],
                            "target": box_high,
                        }
                        entry_idx = i
                        break

            if entry_setup is None:
                continue

            # --- Execute entry on next bar's open ---
            if entry_idx + 1 >= len(scan_data):
                # No next bar within scan window
                continue

            next_bar = scan_data.iloc[entry_idx + 1]
            entry_price = float(next_bar["Open"])
            entry_time = scan_data.index[entry_idx + 1]
            stop = entry_setup["stop"]
            target = entry_setup["target"]
            direction = entry_setup["direction"]

            # --- Manage trade from entry onwards ---
            future_start_idx = entry_idx + 2
            trade_record = None

            for j in range(future_start_idx, len(scan_data)):
                bar = scan_data.iloc[j]
                bar_high = float(bar["High"])
                bar_low = float(bar["Low"])
                bar_close = float(bar["Close"])
                bar_time = scan_data.index[j]

                if direction == "long":
                    if bar_low <= stop:
                        trade_record = self._close(
                            symbol,
                            entry_time, bar_time,
                            entry_price, stop,
                            direction, "stop", stop, target,
                        )
                        break
                    if bar_high >= target:
                        trade_record = self._close(
                            symbol,
                            entry_time, bar_time,
                            entry_price, target,
                            direction, "target", stop, target,
                        )
                        break
                else:  # short
                    if bar_high >= stop:
                        trade_record = self._close(
                            symbol,
                            entry_time, bar_time,
                            entry_price, stop,
                            direction, "stop", stop, target,
                        )
                        break
                    if bar_low <= target:
                        trade_record = self._close(
                            symbol,
                            entry_time, bar_time,
                            entry_price, target,
                            direction, "target", stop, target,
                        )
                        break

                # End-of-day: close at close
                if bar_time.time() >= cfg.market_close:
                    trade_record = self._close(
                        symbol,
                        entry_time, bar_time,
                        entry_price, bar_close,
                        direction, "eod", stop, target,
                    )
                    break

            # If no exit found, force close at last available price
            if trade_record is None and len(scan_data) > future_start_idx:
                last_bar = scan_data.iloc[-1]
                trade_record = self._close(
                    symbol,
                    entry_time, scan_data.index[-1],
                    entry_price, float(last_bar["Close"]),
                    direction, "timeout", stop, target,
                )

            if trade_record is not None:
                trades.append(trade_record)

        return trades

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_atr(daily_df: pd.DataFrame, period: int) -> dict:
        """Compute ATR series, return as dict keyed by date."""
        high = daily_df["High"]
        low = daily_df["Low"]
        close = daily_df["Close"]

        tr1 = high - low
        tr2 = (high - close.shift()).abs()
        tr3 = (low - close.shift()).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(period).mean()

        result = {}
        for idx, val in atr.items():
            result[idx.date()] = val
        return result

    @staticmethod
    def _filter_market_hours(
        df: pd.DataFrame,
        market_open: time,
        market_close: time,
    ) -> pd.DataFrame:
        """Keep only bars within market hours."""
        return df.between_time(market_open, market_close)

    @staticmethod
    def _resample_ohlc(df: pd.DataFrame, freq: str) -> pd.DataFrame:
        """Resample intraday data to specified frequency."""
        agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
        return df.resample(freq).agg(agg).dropna()

    @staticmethod
    def _is_hammer(candle: dict) -> bool:
        """Bullish: long lower wick, close > open."""
        body = abs(candle["Close"] - candle["Open"])
        lower_wick = min(candle["Open"], candle["Close"]) - candle["Low"]
        return (lower_wick >= 2.0 * body) and (candle["Close"] > candle["Open"])

    @staticmethod
    def _is_inverted_hammer(candle: dict) -> bool:
        """Bearish: long upper wick, close < open."""
        body = abs(candle["Close"] - candle["Open"])
        upper_wick = candle["High"] - max(candle["Open"], candle["Close"])
        return (upper_wick >= 2.0 * body) and (candle["Close"] < candle["Open"])

    @staticmethod
    def _is_bullish_engulfing(prev: dict, curr: dict) -> bool:
        """Current green fully contains previous red."""
        return (
            curr["Close"] > curr["Open"]
            and prev["Close"] < prev["Open"]
            and curr["Open"] < prev["Close"]
            and curr["Close"] > prev["Open"]
        )

    @staticmethod
    def _is_bearish_engulfing(prev: dict, curr: dict) -> bool:
        """Current red fully contains previous green."""
        return (
            curr["Close"] < curr["Open"]
            and prev["Close"] > prev["Open"]
            and curr["Open"] > prev["Close"]
            and curr["Close"] < prev["Open"]
        )

    @staticmethod
    def _close(
        symbol: str,
        entry_time: Any,
        exit_time: Any,
        entry_price: float,
        exit_price: float,
        direction: str,
        reason: str,
        stop_loss: float,
        target_price: float,
    ) -> TradeRecord:
        """Create a TradeRecord from entry/exit info."""
        pnl = (
            exit_price - entry_price
            if direction == "long"
            else entry_price - exit_price
        )
        return TradeRecord(
            symbol=symbol,
            direction=direction,
            entry_time=entry_time,
            exit_time=exit_time,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            reason=reason,
            stop_loss=stop_loss,
            target_price=target_price,
        )

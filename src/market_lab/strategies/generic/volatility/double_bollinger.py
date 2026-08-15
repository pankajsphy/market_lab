"""
double_bollinger.py – Double Bollinger Band strategy.

Two overlapping Bollinger Bands identify high-probability reversal and
breakout setups:

  BB1 (slow, wide):  20-period, 2σ on Close  — trend / outer boundary
  BB2 (fast, tight):  4-period, 4σ on Open   — entry trigger

Four signal types
-----------------
1. Reversal      – candle wick touches BOTH bands, closes back inside → fade the move
2. Breakout      – close outside bands AND breaks recent swing level  → follow the move
3. Type-2 setup  – close outside bands but swing level holds          → wait for confirmation
4. Type-2 entry  – prior Type-2 bar + confirming bar direction        → enter on confirmation

Bugs fixed vs original standalone script
-----------------------------------------
- Breakout conditions `close > high` / `close < low` (always False) replaced with
  `close > hist_high` / `close < hist_low` (swing-level comparison).
- Reversal close-inside check upgraded to require close above/below BOTH bands
  (was: above/below the lower of the two, which is a looser condition).
- Type-2 reversal fully implemented (was: `pass` placeholder).
- Global config variables replaced with DoubleBollingerConfig dataclass.
- Signal + trade management unified into generate_signals_full() (no separate
  simulate_trades step).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


# ---------------------------------------------------------------------------
# Configuration dataclass
# ---------------------------------------------------------------------------

@dataclass
class DoubleBollingerConfig(StrategyConfig):
    """
    Configuration for the Double Bollinger Band strategy.

    Inherits from StrategyConfig:
        take_profit_multiple : float = 2.0
        stop_loss_at_box     : bool  = True  (unused here; stops are at the outer band)
    """
    # BB1 — slow outer band (trend reference)
    bb1_period: int   = 20
    bb1_std:    float = 2.0
    bb1_source: str   = "Close"

    # BB2 — fast inner band (entry trigger)
    bb2_period: int   = 4
    bb2_std:    float = 4.0
    bb2_source: str   = "Open"

    # Swing-level lookback (bars)
    swing_lookback: int = 20

    # Tolerance for "touching" a band (fraction of the band price level)
    touch_tolerance: float = 0.01


# ---------------------------------------------------------------------------
# Strategy class
# ---------------------------------------------------------------------------

class DoubleBollingerStrategy(Strategy):
    """
    Double Bollinger Band reversal and breakout strategy.

    Works on any bar interval but is designed for daily bars. Uses
    generate_signals_full() so that Bollinger Bands are computed on the
    complete historical series before any signal is evaluated.

    Usage
    -----
    strategy = DoubleBollingerStrategy(DoubleBollingerConfig())
    engine   = BacktestEngine(BacktestConfig(symbols=["AAPL"], ...))
    result   = engine.run(strategy)
    """

    def __init__(self, config: DoubleBollingerConfig | None = None) -> None:
        super().__init__(config or DoubleBollingerConfig())

    @property
    def cfg(self) -> DoubleBollingerConfig:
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
        Process the complete OHLCV series and return all completed trades.

        Parameters
        ----------
        symbol : Ticker string.
        df     : OHLCV DataFrame sorted by DatetimeIndex.
        """
        cfg = self.cfg

        # Flatten MultiIndex columns produced by recent yfinance versions.
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0] if isinstance(col, tuple) else col for col in df.columns]

        df = df.sort_index().copy()
        df = self._compute_bands(df, cfg)
        df = df.dropna(subset=["BB1_upper", "BB1_lower", "BB2_upper", "BB2_lower"])

        if len(df) < 2:
            return []

        trades: list[TradeRecord] = []
        active:       dict | None = None
        pending_type2: str | None = None  # "long" | "short"

        for i in range(1, len(df)):
            row = df.iloc[i]
            ts  = df.index[i]
            candle = {
                "Open":  float(row["Open"]),
                "High":  float(row["High"]),
                "Low":   float(row["Low"]),
                "Close": float(row["Close"]),
            }

            bb1_upper = float(row["BB1_upper"])
            bb1_lower = float(row["BB1_lower"])
            bb2_upper = float(row["BB2_upper"])
            bb2_lower = float(row["BB2_lower"])

            # Outermost boundaries used for stop placement.
            outer_upper = max(bb1_upper, bb2_upper)
            outer_lower = min(bb1_lower, bb2_lower)

            # ---- Manage open position --------------------------------
            if active is not None:
                direction = active["direction"]
                if direction == "long":
                    if candle["Low"] <= active["stop"]:
                        trades.append(self._close(symbol, active, active["stop"], ts, "stop"))
                        active = None
                        continue
                    if candle["High"] >= active["target"]:
                        trades.append(self._close(symbol, active, active["target"], ts, "target"))
                        active = None
                        continue
                else:  # short
                    if candle["High"] >= active["stop"]:
                        trades.append(self._close(symbol, active, active["stop"], ts, "stop"))
                        active = None
                        continue
                    if candle["Low"] <= active["target"]:
                        trades.append(self._close(symbol, active, active["target"], ts, "target"))
                        active = None
                        continue
                continue  # still in position, skip entry logic

            # ---- Type-2 confirmation from previous bar ---------------
            if pending_type2 is not None:
                if pending_type2 == "long" and candle["Close"] > candle["Open"]:
                    entry  = candle["Close"]
                    stop   = outer_lower
                    target = entry + cfg.take_profit_multiple * (entry - stop)
                    active = dict(direction="long", entry_price=entry,
                                  entry_time=ts, stop=stop, target=target)
                    pending_type2 = None
                    continue
                if pending_type2 == "short" and candle["Close"] < candle["Open"]:
                    entry  = candle["Close"]
                    stop   = outer_upper
                    target = entry - cfg.take_profit_multiple * (stop - entry)
                    active = dict(direction="short", entry_price=entry,
                                  entry_time=ts, stop=stop, target=target)
                    pending_type2 = None
                    continue
                pending_type2 = None  # no confirmation – cancel setup

            # ---- Swing-level context ---------------------------------
            hist_high = float(df["High"].iloc[max(0, i - cfg.swing_lookback):i].max())
            hist_low  = float(df["Low"].iloc[max(0, i - cfg.swing_lookback):i].min())

            # ---- Signal 1: Reversal long (wick to lower bands, close inside) ----
            if (self._touched_lower(candle, bb1_lower, cfg.touch_tolerance) and
                    self._touched_lower(candle, bb2_lower, cfg.touch_tolerance) and
                    candle["Close"] > max(bb1_lower, bb2_lower)):
                entry  = candle["Close"]
                stop   = outer_lower
                target = entry + cfg.take_profit_multiple * (entry - stop)
                active = dict(direction="long", entry_price=entry,
                              entry_time=ts, stop=stop, target=target)
                continue

            # ---- Signal 2: Reversal short (wick to upper bands, close inside) ----
            if (self._touched_upper(candle, bb1_upper, cfg.touch_tolerance) and
                    self._touched_upper(candle, bb2_upper, cfg.touch_tolerance) and
                    candle["Close"] < min(bb1_upper, bb2_upper)):
                entry  = candle["Close"]
                stop   = outer_upper
                target = entry - cfg.take_profit_multiple * (stop - entry)
                active = dict(direction="short", entry_price=entry,
                              entry_time=ts, stop=stop, target=target)
                continue

            # ---- Signal 3: Breakout long (close above bands + above swing high) ----
            # Fix: original used `close > row['High']` which is always False.
            if (candle["Close"] > bb1_upper and
                    candle["Close"] > bb2_upper and
                    candle["Close"] > hist_high):
                entry  = candle["Close"]
                stop   = outer_lower
                target = entry + cfg.take_profit_multiple * (entry - stop)
                active = dict(direction="long", entry_price=entry,
                              entry_time=ts, stop=stop, target=target)
                continue

            # ---- Signal 4: Breakout short (close below bands + below swing low) ----
            # Fix: original used `close < row['Low']` which is always False.
            if (candle["Close"] < bb1_lower and
                    candle["Close"] < bb2_lower and
                    candle["Close"] < hist_low):
                entry  = candle["Close"]
                stop   = outer_upper
                target = entry - cfg.take_profit_multiple * (stop - entry)
                active = dict(direction="short", entry_price=entry,
                              entry_time=ts, stop=stop, target=target)
                continue

            # ---- Signal 5: Type-2 long setup (close below bands, swing low holds) ----
            if (candle["Close"] < bb1_lower and
                    candle["Close"] < bb2_lower and
                    candle["Close"] > hist_low):
                pending_type2 = "long"
                continue

            # ---- Signal 6: Type-2 short setup (close above bands, swing high holds) ----
            if (candle["Close"] > bb1_upper and
                    candle["Close"] > bb2_upper and
                    candle["Close"] < hist_high):
                pending_type2 = "short"
                continue

        # Force-close any remaining open position at end of data.
        if active is not None:
            last_close = float(df.iloc[-1]["Close"])
            trades.append(
                self._close(symbol, active, last_close, df.index[-1], "end_of_data")
            )

        return trades

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_bands(df: pd.DataFrame, cfg: DoubleBollingerConfig) -> pd.DataFrame:
        """Compute BB1 and BB2 indicator columns in-place and return df."""
        src1 = df[cfg.bb1_source] if cfg.bb1_source in df.columns else df["Close"]
        src2 = df[cfg.bb2_source] if cfg.bb2_source in df.columns else df["Open"]

        df["BB1_mid"]   = src1.rolling(cfg.bb1_period).mean()
        df["BB1_std"]   = src1.rolling(cfg.bb1_period).std()
        df["BB1_upper"] = df["BB1_mid"] + cfg.bb1_std * df["BB1_std"]
        df["BB1_lower"] = df["BB1_mid"] - cfg.bb1_std * df["BB1_std"]

        df["BB2_mid"]   = src2.rolling(cfg.bb2_period).mean()
        df["BB2_std"]   = src2.rolling(cfg.bb2_period).std()
        df["BB2_upper"] = df["BB2_mid"] + cfg.bb2_std * df["BB2_std"]
        df["BB2_lower"] = df["BB2_mid"] - cfg.bb2_std * df["BB2_std"]

        return df

    @staticmethod
    def _touched_upper(candle: dict, level: float, tol: float) -> bool:
        """True if the candle's high reached or breached `level` within tolerance."""
        return candle["High"] >= level * (1.0 - tol)

    @staticmethod
    def _touched_lower(candle: dict, level: float, tol: float) -> bool:
        """True if the candle's low reached or breached `level` within tolerance."""
        return candle["Low"] <= level * (1.0 + tol)

    @staticmethod
    def _close(
        symbol: str,
        position: dict,
        exit_price: float,
        exit_time: Any,
        reason: str,
    ) -> TradeRecord:
        direction   = position["direction"]
        entry_price = position["entry_price"]
        pnl = (
            exit_price - entry_price
            if direction == "long"
            else entry_price - exit_price
        )
        return TradeRecord(
            symbol=symbol,
            direction=direction,
            entry_time=position["entry_time"],
            exit_time=exit_time,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            reason=reason,
            stop_loss=float(position["stop"]),
            target_price=float(position["target"]),
        )
        print("No trades executed.")
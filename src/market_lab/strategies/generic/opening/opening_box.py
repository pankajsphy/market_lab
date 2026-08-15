"""
opening_box.py – US Opening-Box intraday strategy.

Strategy rules (verbatim from trading_strategy.md):

1. Build a box from the first 60 minutes of the US session (9:30 ET).
2. Derive box_high, box_low, midline.
3. Scan the next 120 minutes for:
   a. Range rejections at box top/bottom.
   b. Breakout-then-pullback entries (no breakout chasing).
4. Stop at box boundary; target = entry ± N × box_height.
5. Force-close open positions at end of execution window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


# ---------------------------------------------------------------------------
# Candle-pattern helpers
# ---------------------------------------------------------------------------

def _bullish_rejection(
    candle: dict,
    level: float,
    box_height: float,
    wick_ratio: float,
    close_distance_pct: float,
) -> bool:
    """
    Bullish rejection near support level `L`:
    - Low probes at or below L
    - Close ≥ L + close_distance_pct × box_height
    - Lower wick ≥ wick_ratio × candle range
    """
    low = candle["Low"]
    high = candle["High"]
    close = candle["Close"]
    open_ = candle["Open"]
    candle_range = high - low
    if candle_range <= 0:
        return False
    lower_wick = min(close, open_) - low
    return (
        low <= level
        and close >= level + close_distance_pct * box_height
        and lower_wick / candle_range >= wick_ratio
    )


def _bearish_rejection(
    candle: dict,
    level: float,
    box_height: float,
    wick_ratio: float,
    close_distance_pct: float,
) -> bool:
    """
    Bearish rejection near resistance level `L`:
    - High probes at or above L
    - Close ≤ L - close_distance_pct × box_height
    - Upper wick ≥ wick_ratio × candle range
    """
    low = candle["Low"]
    high = candle["High"]
    close = candle["Close"]
    open_ = candle["Open"]
    candle_range = high - low
    if candle_range <= 0:
        return False
    upper_wick = high - max(close, open_)
    return (
        high >= level
        and close <= level - close_distance_pct * box_height
        and upper_wick / candle_range >= wick_ratio
    )


def _build_box(
    day_df: pd.DataFrame,
    start_idx: int,
    box_duration_minutes: int,
    tf_minutes: int,
) -> tuple[float, float, float] | None:
    """
    Return (box_high, box_low, box_close) for the opening window,
    or None if there are not enough bars.
    """
    num_bars = box_duration_minutes // tf_minutes
    segment = day_df.iloc[start_idx : start_idx + num_bars]
    if len(segment) < num_bars:
        return None
    return (
        float(segment["High"].max()),
        float(segment["Low"].min()),
        float(segment["Close"].iloc[-1]),
    )


# ---------------------------------------------------------------------------
# Configuration dataclass
# ---------------------------------------------------------------------------

@dataclass
class OpeningBoxConfig(StrategyConfig):
    """
    All tunable parameters for the Opening-Box strategy.

    Inherits from StrategyConfig:
        take_profit_multiple : float = 2.0
        stop_loss_at_box     : bool  = True
    """
    us_open: time = field(default_factory=lambda: time(9, 30))
    box_duration_minutes: int = 60
    tf_minutes: int = 5
    post_box_window_minutes: int = 120
    wick_ratio_threshold: float = 0.5
    close_distance_pct: float = 0.10


# ---------------------------------------------------------------------------
# Strategy class
# ---------------------------------------------------------------------------

class OpeningBoxStrategy(Strategy):
    """
    US Opening-Box range and breakout-pullback strategy.

    Usage
    -----
    config = OpeningBoxConfig(take_profit_multiple=2.0)
    strategy = OpeningBoxStrategy(config)

    # Use directly via BacktestEngine, or call generate_signals() per day.
    """

    def __init__(self, config: OpeningBoxConfig | None = None) -> None:
        super().__init__(config or OpeningBoxConfig())

    @property
    def cfg(self) -> OpeningBoxConfig:
        return self.config  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Core signal generation (one trading day)
    # ------------------------------------------------------------------

    def generate_signals(
        self,
        symbol: str,
        day_df: pd.DataFrame,
        timestamp_col: str,
    ) -> list[TradeRecord]:
        """
        Scan a single day's bars and return all completed TradeRecord objects.
        `day_df` must be reset-indexed with `timestamp_col` as the first column.
        """
        cfg = self.cfg

        # --- Find first bar at or after US open ---
        open_mask = day_df[timestamp_col].apply(lambda x: x.time() >= cfg.us_open)
        if not open_mask.any():
            return []
        first_open = int(open_mask.idxmax())

        # --- Build the opening box ---
        box_info = _build_box(day_df, first_open, cfg.box_duration_minutes, cfg.tf_minutes)
        if box_info is None:
            return []
        box_high, box_low, _ = box_info
        box_height = box_high - box_low
        if box_height <= 0:
            return []
        midline = (box_high + box_low) / 2.0

        # --- Execution window ---
        bars_in_box = cfg.box_duration_minutes // cfg.tf_minutes
        bars_in_window = cfg.post_box_window_minutes // cfg.tf_minutes
        start_scan = first_open + bars_in_box
        end_scan = min(len(day_df), start_scan + bars_in_window)
        if start_scan >= end_scan:
            return []

        trades: list[TradeRecord] = []
        active: dict | None = None
        breakout_state: str | None = None  # None | 'up' | 'down'

        for i in range(start_scan, end_scan):
            row = day_df.iloc[i]
            ts = row[timestamp_col]
            candle = {
                "Open":  float(row["Open"]),
                "High":  float(row["High"]),
                "Low":   float(row["Low"]),
                "Close": float(row["Close"]),
            }
            close_price = candle["Close"]

            if active is None:
                # ---- No position: look for entry ----
                if breakout_state is None:
                    if close_price > box_high:
                        breakout_state = "up"
                        continue
                    if close_price < box_low:
                        breakout_state = "down"
                        continue

                    # Range rejection short at top
                    if _bearish_rejection(candle, box_high, box_height,
                                          cfg.wick_ratio_threshold, cfg.close_distance_pct):
                        stop = box_high if cfg.stop_loss_at_box else close_price + box_height
                        active = dict(
                            direction="short", entry_price=close_price, entry_time=ts,
                            stop=stop,
                            target=close_price - cfg.take_profit_multiple * box_height,
                        )
                        continue

                    # Range rejection long at bottom
                    if _bullish_rejection(candle, box_low, box_height,
                                          cfg.wick_ratio_threshold, cfg.close_distance_pct):
                        stop = box_low if cfg.stop_loss_at_box else close_price - box_height
                        active = dict(
                            direction="long", entry_price=close_price, entry_time=ts,
                            stop=stop,
                            target=close_price + cfg.take_profit_multiple * box_height,
                        )
                        continue

                elif breakout_state == "up":
                    # Invalidate if price retreats back through midline
                    if close_price < midline:
                        breakout_state = None
                        continue
                    # Pullback-long at retested box top
                    if _bullish_rejection(candle, box_high, box_height,
                                          cfg.wick_ratio_threshold, cfg.close_distance_pct):
                        stop = box_low if cfg.stop_loss_at_box else close_price - box_height
                        active = dict(
                            direction="long", entry_price=close_price, entry_time=ts,
                            stop=stop,
                            target=close_price + cfg.take_profit_multiple * box_height,
                        )
                        breakout_state = None
                        continue

                elif breakout_state == "down":
                    if close_price > midline:
                        breakout_state = None
                        continue
                    # Pullback-short at retested box bottom
                    if _bearish_rejection(candle, box_low, box_height,
                                          cfg.wick_ratio_threshold, cfg.close_distance_pct):
                        stop = box_high if cfg.stop_loss_at_box else close_price + box_height
                        active = dict(
                            direction="short", entry_price=close_price, entry_time=ts,
                            stop=stop,
                            target=close_price - cfg.take_profit_multiple * box_height,
                        )
                        breakout_state = None
                        continue

            else:
                # ---- Position open: manage stop/target ----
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

                # End-of-window forced exit
                if i == end_scan - 1:
                    trades.append(self._close(symbol, active, close_price, ts, "window_close"))
                    active = None

        return trades

    # ------------------------------------------------------------------
    # Helper
    # ------------------------------------------------------------------

    @staticmethod
    def _close(
        symbol: str,
        position: dict,
        exit_price: float,
        exit_time: Any,
        reason: str,
    ) -> TradeRecord:
        direction = position["direction"]
        entry_price = position["entry_price"]
        pnl = (exit_price - entry_price) if direction == "long" else (entry_price - exit_price)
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

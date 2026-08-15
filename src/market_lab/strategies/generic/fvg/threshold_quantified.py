"""Threshold strategy using quantified FVG and engulfing strength values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from market_lab.core.patterns.fvg_engulfing import quantify_fvg_and_engulfing
from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class QuantifiedFVGEngulfingConfig(StrategyConfig):
    atr_period: int = 14
    fvg_threshold: float = 0.25
    engulf_threshold: float = 0.20
    score_threshold: float = 0.75
    stop_atr_multiple: float = 1.0
    risk_reward: float = 2.0
    max_hold_bars: int = 24


class QuantifiedFVGEngulfingStrategy(Strategy):
    def __init__(self, config: QuantifiedFVGEngulfingConfig | None = None) -> None:
        super().__init__(config or QuantifiedFVGEngulfingConfig())

    @property
    def cfg(self) -> QuantifiedFVGEngulfingConfig:
        return self.config  # type: ignore[return-value]

    def generate_signals_full(self, symbol: str, df: pd.DataFrame) -> list[TradeRecord]:
        cfg = self.cfg
        if df is None or df.empty:
            return []

        data = self._normalize_ohlcv(df)
        if data is None or len(data) < cfg.atr_period + 5:
            return []

        data = data.sort_index().copy()
        q = quantify_fvg_and_engulfing(
            open_price=data["open"],
            high=data["high"],
            low=data["low"],
            close=data["close"],
            atr_period=cfg.atr_period,
        )
        data = pd.concat([data, q], axis=1)

        trades: list[TradeRecord] = []
        active: dict[str, Any] | None = None

        warmup = cfg.atr_period + 3
        for i in range(warmup, len(data)):
            row = data.iloc[i]
            ts = data.index[i]
            high = float(row["high"])
            low = float(row["low"])
            close = float(row["close"])

            if active is not None:
                direction = str(active["direction"])
                stop_loss = float(active["stop_loss"])
                target_price = float(active["target_price"])

                if direction == "long":
                    if low <= stop_loss:
                        trades.append(self._close(symbol, active, stop_loss, ts, "stop"))
                        active = None
                        continue
                    if high >= target_price:
                        trades.append(self._close(symbol, active, target_price, ts, "target"))
                        active = None
                        continue
                else:
                    if high >= stop_loss:
                        trades.append(self._close(symbol, active, stop_loss, ts, "stop"))
                        active = None
                        continue
                    if low <= target_price:
                        trades.append(self._close(symbol, active, target_price, ts, "target"))
                        active = None
                        continue

                if i - int(active["entry_idx"]) >= cfg.max_hold_bars:
                    trades.append(self._close(symbol, active, close, ts, "time_exit"))
                    active = None
                    continue

            if active is not None:
                continue

            bull_ok = (
                float(row["bullish_fvg_value"]) >= cfg.fvg_threshold
                and float(row["bullish_engulf_value"]) >= cfg.engulf_threshold
            ) or float(row["bullish_score"]) >= cfg.score_threshold

            bear_ok = (
                float(row["bearish_fvg_value"]) >= cfg.fvg_threshold
                and float(row["bearish_engulf_value"]) >= cfg.engulf_threshold
            ) or float(row["bearish_score"]) >= cfg.score_threshold

            if not bull_ok and not bear_ok:
                continue

            direction: str
            if bull_ok and bear_ok:
                direction = "long" if float(row["net_score"]) >= 0 else "short"
            else:
                direction = "long" if bull_ok else "short"

            if i + 1 >= len(data):
                break

            entry_idx = i + 1
            entry_row = data.iloc[entry_idx]
            entry_time = data.index[entry_idx]
            entry_price = float(entry_row["open"])
            atr = float(row["atr"]) if float(row["atr"]) > 0 else float((row["high"] - row["low"]))

            if atr <= 0:
                continue

            stop_offset = cfg.stop_atr_multiple * atr
            if direction == "long":
                stop_loss = entry_price - stop_offset
                risk = entry_price - stop_loss
                target_price = entry_price + cfg.risk_reward * risk
            else:
                stop_loss = entry_price + stop_offset
                risk = stop_loss - entry_price
                target_price = entry_price - cfg.risk_reward * risk

            active = {
                "direction": direction,
                "entry_idx": entry_idx,
                "entry_time": entry_time,
                "entry_price": entry_price,
                "stop_loss": float(stop_loss),
                "target_price": float(target_price),
            }

        if active is not None:
            last_ts = data.index[-1]
            last_close = float(data.iloc[-1]["close"])
            trades.append(self._close(symbol, active, last_close, last_ts, "window_close"))

        return trades

    @staticmethod
    def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame | None:
        out = df.copy()
        if isinstance(out.columns, pd.MultiIndex):
            out.columns = [c[0] if isinstance(c, tuple) else c for c in out.columns]

        mapping = {
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
            "open": "open",
            "high": "high",
            "low": "low",
            "close": "close",
            "volume": "volume",
        }
        out = out.rename(columns={c: mapping[c] for c in out.columns if c in mapping})

        needed = {"open", "high", "low", "close"}
        if not needed.issubset(out.columns):
            return None
        return out

    @staticmethod
    def _close(
        symbol: str,
        position: dict[str, Any],
        exit_price: float,
        exit_time: Any,
        reason: str,
    ) -> TradeRecord:
        direction = str(position["direction"])
        entry_price = float(position["entry_price"])
        pnl = exit_price - entry_price if direction == "long" else entry_price - exit_price
        return TradeRecord(
            symbol=symbol,
            direction=direction,
            entry_time=position["entry_time"],
            exit_time=exit_time,
            entry_price=entry_price,
            exit_price=exit_price,
            pnl=pnl,
            reason=reason,
            stop_loss=float(position["stop_loss"]),
            target_price=float(position["target_price"]),
        )

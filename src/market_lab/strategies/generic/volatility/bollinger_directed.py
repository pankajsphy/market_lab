"""Bollinger Directed strategy adapted from provided Pine Script.

Pine behavior mirrored:
- Compute Bollinger Bands from close, length, mult.
- Long signal on crossover(close, lower) -> place long stop entry at lower.
- Short signal on crossunder(close, upper) -> place short stop entry at upper.
- If signal is absent, cancel corresponding pending order.
- OCA behavior: placing one side cancels the other.
- Direction gate: long-only, short-only, or both.

Since Pine script does not specify explicit SL/TP exits, this adaptation exits
open positions only when an opposite order fills (reverse) or at end-of-data.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class BollingerDirectedConfig(StrategyConfig):
    length: int = 20
    mult: float = 2.0
    direction: int = 0  # -1 short only, 0 both, 1 long only


class BollingerDirectedStrategy(Strategy):
    def __init__(self, config: BollingerDirectedConfig | None = None) -> None:
        super().__init__(config or BollingerDirectedConfig())

    @property
    def cfg(self) -> BollingerDirectedConfig:
        return self.config  # type: ignore[return-value]

    def generate_signals_full(self, symbol: str, df: pd.DataFrame) -> list[TradeRecord]:
        cfg = self.cfg
        if df is None or df.empty:
            return []

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]

        data = df.sort_index().copy()
        if "Close" not in data.columns or "High" not in data.columns or "Low" not in data.columns:
            return []

        source = data["Close"].astype(float)
        basis = source.rolling(cfg.length).mean()
        dev = cfg.mult * source.rolling(cfg.length).std(ddof=0)
        upper = basis + dev
        lower = basis - dev

        data["bb_upper"] = upper
        data["bb_lower"] = lower
        data = data.dropna(subset=["bb_upper", "bb_lower"])
        if len(data) < 2:
            return []

        allow_long = cfg.direction >= 0
        allow_short = cfg.direction <= 0

        pending_long_stop: float | None = None
        pending_short_stop: float | None = None

        active: dict[str, Any] | None = None
        trades: list[TradeRecord] = []

        for i in range(1, len(data)):
            prev = data.iloc[i - 1]
            curr = data.iloc[i]
            ts = data.index[i]

            prev_close = float(prev["Close"])
            curr_close = float(curr["Close"])
            prev_lower = float(prev["bb_lower"])
            curr_lower = float(curr["bb_lower"])
            prev_upper = float(prev["bb_upper"])
            curr_upper = float(curr["bb_upper"])

            crossover_lower = prev_close <= prev_lower and curr_close > curr_lower
            crossunder_upper = prev_close >= prev_upper and curr_close < curr_upper

            # Pine-equivalent order maintenance with OCA behavior.
            if crossover_lower and allow_long:
                pending_long_stop = curr_lower
                pending_short_stop = None
            else:
                pending_long_stop = None

            if crossunder_upper and allow_short:
                pending_short_stop = curr_upper
                pending_long_stop = None
            else:
                pending_short_stop = None

            high = float(curr["High"])
            low = float(curr["Low"])

            filled_side: str | None = None
            filled_price: float | None = None

            if pending_long_stop is not None and high >= pending_long_stop:
                filled_side = "long"
                filled_price = pending_long_stop
                pending_long_stop = None
                pending_short_stop = None
            elif pending_short_stop is not None and low <= pending_short_stop:
                filled_side = "short"
                filled_price = pending_short_stop
                pending_short_stop = None
                pending_long_stop = None

            if filled_side is None or filled_price is None:
                continue

            if active is None:
                active = {
                    "direction": filled_side,
                    "entry_time": ts,
                    "entry_price": filled_price,
                }
                continue

            if active["direction"] == filled_side:
                # Keep the existing position; same-direction signal does not stack.
                continue

            trades.append(
                self._close(
                    symbol=symbol,
                    position=active,
                    exit_price=filled_price,
                    exit_time=ts,
                    reason="reverse",
                )
            )
            active = {
                "direction": filled_side,
                "entry_time": ts,
                "entry_price": filled_price,
            }

        if active is not None:
            last_ts = data.index[-1]
            last_close = float(data.iloc[-1]["Close"])
            trades.append(
                self._close(
                    symbol=symbol,
                    position=active,
                    exit_price=last_close,
                    exit_time=last_ts,
                    reason="window_close",
                )
            )

        return trades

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
            stop_loss=None,
            target_price=None,
        )

"""
FVG day-trading strategy.

Implements the pseudocode in `docs/pseudocodes/FVG_daily_trade.txt`:
- Build key levels from the first 15-minute candle (09:30 ET).
- Confirm direction on 5-minute bars via key-level break + FVG.
- Place a limit-style entry at FVG boundary on retest.
- Use fixed 2R target and hold until stop/target/window close.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class FVGDayTradeConfig(StrategyConfig):
    market_open: time = field(default_factory=lambda: time(9, 30))
    market_close: time = field(default_factory=lambda: time(16, 0))
    tick_size: float = 0.01
    risk_reward: float = 2.0


class FVGDayTradeStrategy(Strategy):
    def __init__(self, config: FVGDayTradeConfig | None = None) -> None:
        super().__init__(config or FVGDayTradeConfig())

    @property
    def cfg(self) -> FVGDayTradeConfig:
        return self.config  # type: ignore[return-value]

    def generate_signals_full(self, symbol: str, df: pd.DataFrame) -> list[TradeRecord]:
        if df is None or df.empty:
            return []

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]

        data = df.sort_index().copy()
        data = data.between_time(self.cfg.market_open, self.cfg.market_close)
        if data.empty:
            return []

        # Strategy runs on 5-minute bars.
        bars5 = data.resample("5min").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
        ).dropna(subset=["Open", "High", "Low", "Close"])
        if bars5.empty:
            return []

        records: list[TradeRecord] = []
        bars5["_date"] = bars5.index.date

        for _, day in bars5.groupby("_date"):
            day = day.drop(columns=["_date"]).copy()
            rec = self._run_day(symbol, day)
            if rec is not None:
                records.append(rec)

        return records

    def _run_day(self, symbol: str, day: pd.DataFrame) -> TradeRecord | None:
        if len(day) < 10:
            return None

        # First 15-minute candle from first 3 five-minute bars.
        open_15 = day.iloc[:3]
        if len(open_15) < 3:
            return None

        resistance = float(open_15["High"].max())
        support = float(open_15["Low"].min())

        bars = day.iloc[3:].copy()
        direction: str | None = None
        fvg: dict[str, float] | None = None
        signal_idx: int | None = None

        for i in range(2, len(bars)):
            c0 = bars.iloc[i - 2]
            c1 = bars.iloc[i - 1]
            c2 = bars.iloc[i]

            if direction is None:
                if float(c2["Close"]) > resistance:
                    gap = self._bullish_fvg(c0, c1, c2)
                    if gap is not None:
                        direction = "long"
                        fvg = gap
                        signal_idx = i
                elif float(c2["Close"]) < support:
                    gap = self._bearish_fvg(c0, c1, c2)
                    if gap is not None:
                        direction = "short"
                        fvg = gap
                        signal_idx = i
                continue

            if fvg is None or signal_idx is None:
                continue

            # Limit order at FVG boundary and wait for retest execution.
            if direction == "long":
                entry_price = fvg["bottom"]
                stop = fvg["anchor_low"] - self.cfg.tick_size
                if stop >= entry_price:
                    return None
                target = entry_price + (entry_price - stop) * self.cfg.risk_reward
                return self._wait_and_manage(
                    symbol, bars, i, direction, entry_price, stop, target
                )

            entry_price = fvg["top"]
            stop = fvg["anchor_high"] + self.cfg.tick_size
            if stop <= entry_price:
                return None
            target = entry_price - (stop - entry_price) * self.cfg.risk_reward
            return self._wait_and_manage(symbol, bars, i, direction, entry_price, stop, target)

        return None

    def _wait_and_manage(
        self,
        symbol: str,
        bars: pd.DataFrame,
        start_idx: int,
        direction: str,
        entry_price: float,
        stop: float,
        target: float,
    ) -> TradeRecord | None:
        # Wait for limit fill.
        entry_time: Any | None = None
        manage_start = start_idx

        for j in range(start_idx, len(bars)):
            bar = bars.iloc[j]
            ts = bars.index[j]
            low = float(bar["Low"])
            high = float(bar["High"])

            if direction == "long" and low <= entry_price <= high:
                entry_time = ts
                manage_start = j + 1
                break
            if direction == "short" and low <= entry_price <= high:
                entry_time = ts
                manage_start = j + 1
                break

        if entry_time is None:
            return None

        # Manage filled position.
        for j in range(manage_start, len(bars)):
            bar = bars.iloc[j]
            ts = bars.index[j]
            low = float(bar["Low"])
            high = float(bar["High"])
            close = float(bar["Close"])

            if direction == "long":
                if low <= stop:
                    return self._close(symbol, direction, entry_time, ts, entry_price, stop, "stop", stop, target)
                if high >= target:
                    return self._close(symbol, direction, entry_time, ts, entry_price, target, "target", stop, target)
            else:
                if high >= stop:
                    return self._close(symbol, direction, entry_time, ts, entry_price, stop, "stop", stop, target)
                if low <= target:
                    return self._close(symbol, direction, entry_time, ts, entry_price, target, "target", stop, target)

            if ts.time() >= self.cfg.market_close:
                return self._close(symbol, direction, entry_time, ts, entry_price, close, "window_close", stop, target)

        last_ts = bars.index[-1]
        last_close = float(bars.iloc[-1]["Close"])
        return self._close(symbol, direction, entry_time, last_ts, entry_price, last_close, "window_close", stop, target)

    # Verified equivalent to `market_lab.core.pd_array.find_fair_value_gaps`'s
    # 3-candle condition (Phase 5 consolidation) -- kept inline rather than
    # redirected since this class's per-bar loop already carries c0/c1/c2
    # and needs the check per-triple, not as a whole-dataframe pre-scan.
    @staticmethod
    def _bullish_fvg(c0: pd.Series, _c1: pd.Series, c2: pd.Series) -> dict[str, float] | None:
        c0_high = float(c0["High"])
        c2_low = float(c2["Low"])
        if c2_low > c0_high:
            return {
                "bottom": c0_high,
                "top": c2_low,
                "anchor_low": float(c0["Low"]),
                "anchor_high": float(c2["High"]),
            }
        return None

    @staticmethod
    def _bearish_fvg(c0: pd.Series, _c1: pd.Series, c2: pd.Series) -> dict[str, float] | None:
        c0_low = float(c0["Low"])
        c2_high = float(c2["High"])
        if c2_high < c0_low:
            return {
                "bottom": c2_high,
                "top": c0_low,
                "anchor_low": float(c2["Low"]),
                "anchor_high": float(c0["High"]),
            }
        return None

    @staticmethod
    def _close(
        symbol: str,
        direction: str,
        entry_time: Any,
        exit_time: Any,
        entry_price: float,
        exit_price: float,
        reason: str,
        stop_loss: float,
        target_price: float,
    ) -> TradeRecord:
        pnl = exit_price - entry_price if direction == "long" else entry_price - exit_price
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

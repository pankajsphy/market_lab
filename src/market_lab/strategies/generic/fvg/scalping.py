"""
FVG scalping strategy.

Implements the pseudocode in `docs/pseudocodes/FVG_scalping.txt`:
- Build key levels from the first 5-minute candle (09:30 ET).
- Confirm direction on 1-minute bars via key-level break + FVG.
- Wait for FVG retest + engulfing confirmation.
- Enter market, use fixed 3R target, and let the trade run to stop/target/window close.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class FVGScalpingConfig(StrategyConfig):
    market_open: time = field(default_factory=lambda: time(9, 30))
    market_close: time = field(default_factory=lambda: time(16, 0))
    tick_size: float = 0.01
    risk_reward: float = 3.0


class FVGScalpingStrategy(Strategy):
    def __init__(self, config: FVGScalpingConfig | None = None) -> None:
        super().__init__(config or FVGScalpingConfig())

    @property
    def cfg(self) -> FVGScalpingConfig:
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

        records: list[TradeRecord] = []
        data["_date"] = data.index.date

        for _, day in data.groupby("_date"):
            day = day.drop(columns=["_date"]).copy()
            rec = self._run_day(symbol, day)
            if rec is not None:
                records.append(rec)

        return records

    def _run_day(self, symbol: str, day: pd.DataFrame) -> TradeRecord | None:
        if len(day) < 20:
            return None

        # Opening 5-minute candle from 1-minute bars.
        open_slice = day.between_time(self.cfg.market_open, time(9, 34))
        if len(open_slice) < 5:
            return None

        resistance = float(open_slice["High"].max())
        support = float(open_slice["Low"].min())

        bars = day.iloc[5:].copy()
        direction: str | None = None
        fvg: dict[str, float] | None = None
        retest_start_idx: int | None = None

        for i in range(2, len(bars)):
            c0 = bars.iloc[i - 2]
            c1 = bars.iloc[i - 1]
            c2 = bars.iloc[i]

            # Step 2: direction on break + FVG formation.
            if direction is None:
                if float(c2["Close"]) > resistance:
                    gap = self._bullish_fvg(c0, c1, c2)
                    if gap is not None:
                        direction = "long"
                        fvg = gap
                elif float(c2["Close"]) < support:
                    gap = self._bearish_fvg(c0, c1, c2)
                    if gap is not None:
                        direction = "short"
                        fvg = gap
                continue

            if fvg is None:
                continue

            # Wait for retest into FVG zone.
            if retest_start_idx is None:
                if self._retests_fvg(c2, fvg):
                    retest_start_idx = i
                continue

            # After retest, wait for engulfing confirmation.
            prev = bars.iloc[i - 1]
            curr = c2
            if direction == "long" and self._bullish_engulfing(prev, curr):
                entry_price = float(curr["Close"])
                window = bars.iloc[retest_start_idx : i + 1]
                stop = float(window["Low"].min()) - self.cfg.tick_size
                if stop >= entry_price:
                    return None
                target = entry_price + (entry_price - stop) * self.cfg.risk_reward
                return self._manage_trade(symbol, bars, i + 1, direction, entry_price, stop, target)

            if direction == "short" and self._bearish_engulfing(prev, curr):
                entry_price = float(curr["Close"])
                window = bars.iloc[retest_start_idx : i + 1]
                stop = float(window["High"].max()) + self.cfg.tick_size
                if stop <= entry_price:
                    return None
                target = entry_price - (stop - entry_price) * self.cfg.risk_reward
                return self._manage_trade(symbol, bars, i + 1, direction, entry_price, stop, target)

        return None

    def _manage_trade(
        self,
        symbol: str,
        bars: pd.DataFrame,
        start_idx: int,
        direction: str,
        entry_price: float,
        stop: float,
        target: float,
    ) -> TradeRecord | None:
        if start_idx >= len(bars):
            return None

        entry_time = bars.index[start_idx]

        for j in range(start_idx, len(bars)):
            bar = bars.iloc[j]
            ts = bars.index[j]
            high = float(bar["High"])
            low = float(bar["Low"])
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
    # 3-candle condition (Phase 5 consolidation) -- kept inline for the same
    # reason as FVGDayTradeStrategy's own copy of this method.
    @staticmethod
    def _bullish_fvg(c0: pd.Series, _c1: pd.Series, c2: pd.Series) -> dict[str, float] | None:
        # Gap up imbalance: candle 3 low above candle 1 high.
        c0_high = float(c0["High"])
        c2_low = float(c2["Low"])
        if c2_low > c0_high:
            return {"bottom": c0_high, "top": c2_low}
        return None

    @staticmethod
    def _bearish_fvg(c0: pd.Series, _c1: pd.Series, c2: pd.Series) -> dict[str, float] | None:
        # Gap down imbalance: candle 3 high below candle 1 low.
        c0_low = float(c0["Low"])
        c2_high = float(c2["High"])
        if c2_high < c0_low:
            return {"bottom": c2_high, "top": c0_low}
        return None

    @staticmethod
    def _retests_fvg(candle: pd.Series, fvg: dict[str, float]) -> bool:
        low = float(candle["Low"])
        high = float(candle["High"])
        return high >= fvg["bottom"] and low <= fvg["top"]

    @staticmethod
    def _bullish_engulfing(prev: pd.Series, curr: pd.Series) -> bool:
        return (
            float(curr["Close"]) > float(curr["Open"])
            and float(prev["Close"]) < float(prev["Open"])
            and float(curr["Open"]) < float(prev["Close"])
            and float(curr["Close"]) > float(prev["Open"])
        )

    @staticmethod
    def _bearish_engulfing(prev: pd.Series, curr: pd.Series) -> bool:
        return (
            float(curr["Close"]) < float(curr["Open"])
            and float(prev["Close"]) > float(prev["Open"])
            and float(curr["Open"]) > float(prev["Close"])
            and float(curr["Close"]) < float(prev["Open"])
        )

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

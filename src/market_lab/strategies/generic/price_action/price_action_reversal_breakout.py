"""Price-action reversal/breakout strategy derived from price_action.rules.

Implements:
- Trend/range bias using EMA(21), slope, and structure windows.
- Trendline-break behavior with "new extreme" requirement before counter-trend reversals.
- Range fake-breakout fades (breakout failure back into range).
- Two-leg pullback + signal-bar confirmation for entries.
- Stop/target/window-close exits.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class PriceActionReversalBreakoutConfig(StrategyConfig):
    ema_period: int = 21
    atr_period: int = 14
    range_lookback: int = 30
    range_width_threshold: float = 0.03
    slope_threshold: float = 0.0002
    swing_lookback: int = 5
    pullback_lookback: int = 14
    entry_buffer_atr: float = 0.05
    stop_buffer_atr: float = 0.10
    risk_reward: float = 2.0
    signal_valid_bars: int = 3


class PriceActionReversalBreakoutStrategy(Strategy):
    def __init__(self, config: PriceActionReversalBreakoutConfig | None = None) -> None:
        super().__init__(config or PriceActionReversalBreakoutConfig())

    @property
    def cfg(self) -> PriceActionReversalBreakoutConfig:
        return self.config  # type: ignore[return-value]

    def generate_signals_full(self, symbol: str, df: pd.DataFrame) -> list[TradeRecord]:
        cfg = self.cfg
        if df is None or df.empty:
            return []

        data = self._normalize_ohlcv(df)
        if data is None or len(data) < max(cfg.range_lookback, cfg.ema_period) + 5:
            return []

        data = data.sort_index().copy()
        data["ema21"] = data["close"].ewm(span=cfg.ema_period, adjust=False).mean()
        data["ema_slope"] = data["ema21"].pct_change().fillna(0.0)

        prev_close = data["close"].shift(1)
        tr = pd.concat(
            [
                (data["high"] - data["low"]).abs(),
                (data["high"] - prev_close).abs(),
                (data["low"] - prev_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        data["atr"] = tr.ewm(alpha=1 / cfg.atr_period, adjust=False).mean().replace(0, np.nan)

        data["range_high"] = data["high"].rolling(cfg.range_lookback).max()
        data["range_low"] = data["low"].rolling(cfg.range_lookback).min()
        data["range_width"] = (data["range_high"] - data["range_low"]) / data["close"].replace(0, np.nan)

        trades: list[TradeRecord] = []
        active: dict[str, Any] | None = None
        pending: dict[str, Any] | None = None

        broken_trend: str | None = None
        pre_break_extreme: float | None = None
        new_extreme_seen = False

        warmup = max(cfg.range_lookback, cfg.ema_period, cfg.pullback_lookback) + 2

        for i in range(warmup, len(data)):
            row = data.iloc[i]
            ts = data.index[i]
            high = float(row["high"])
            low = float(row["low"])
            close = float(row["close"])

            if active is not None:
                stop = float(active["stop_loss"])
                target = float(active["target_price"])
                direction = str(active["direction"])

                if direction == "long":
                    if low <= stop:
                        trades.append(self._close(symbol, active, stop, ts, "stop"))
                        active = None
                        continue
                    if high >= target:
                        trades.append(self._close(symbol, active, target, ts, "target"))
                        active = None
                        continue
                else:
                    if high >= stop:
                        trades.append(self._close(symbol, active, stop, ts, "stop"))
                        active = None
                        continue
                    if low <= target:
                        trades.append(self._close(symbol, active, target, ts, "target"))
                        active = None
                        continue

            if pending is not None:
                if i > int(pending["expires_at"]):
                    pending = None
                else:
                    if pending["direction"] == "long" and high >= float(pending["entry_price"]):
                        active = pending.copy()
                        active["entry_time"] = ts
                        pending = None
                        continue
                    if pending["direction"] == "short" and low <= float(pending["entry_price"]):
                        active = pending.copy()
                        active["entry_time"] = ts
                        pending = None
                        continue

            if active is not None or pending is not None:
                continue

            bias = self._market_bias(data, i)
            if bias in {"uptrend", "downtrend"}:
                broken_trend, pre_break_extreme, new_extreme_seen = self._update_break_state(
                    data=data,
                    i=i,
                    bias=bias,
                    broken_trend=broken_trend,
                    pre_break_extreme=pre_break_extreme,
                    new_extreme_seen=new_extreme_seen,
                )

            signal = self._build_signal(
                data=data,
                i=i,
                bias=bias,
                broken_trend=broken_trend,
                new_extreme_seen=new_extreme_seen,
            )
            if signal is None:
                continue

            atr_val = float(row["atr"]) if pd.notna(row["atr"]) else float((row["high"] - row["low"]))
            if atr_val <= 0:
                continue

            direction = signal["direction"]
            signal_high = float(row["high"])
            signal_low = float(row["low"])

            if direction == "long":
                entry = signal_high + cfg.entry_buffer_atr * atr_val
                stop = signal_low - cfg.stop_buffer_atr * atr_val
                risk = entry - stop
                if risk <= 0:
                    continue
                target = entry + cfg.risk_reward * risk
            else:
                entry = signal_low - cfg.entry_buffer_atr * atr_val
                stop = signal_high + cfg.stop_buffer_atr * atr_val
                risk = stop - entry
                if risk <= 0:
                    continue
                target = entry - cfg.risk_reward * risk

            pending = {
                "direction": direction,
                "entry_price": float(entry),
                "stop_loss": float(stop),
                "target_price": float(target),
                "expires_at": i + cfg.signal_valid_bars,
            }

        if active is not None:
            last_ts = data.index[-1]
            last_close = float(data.iloc[-1]["close"])
            trades.append(self._close(symbol, active, last_close, last_ts, "window_close"))

        return trades

    def _market_bias(self, data: pd.DataFrame, i: int) -> str:
        cfg = self.cfg
        row = data.iloc[i]
        close = float(row["close"])
        ema = float(row["ema21"])
        slope = float(row["ema_slope"])
        width = float(row["range_width"]) if pd.notna(row["range_width"]) else 1.0

        in_range = width <= cfg.range_width_threshold and abs(slope) <= cfg.slope_threshold
        if in_range:
            return "range"
        if close >= ema and slope > -cfg.slope_threshold:
            return "uptrend"
        if close <= ema and slope < cfg.slope_threshold:
            return "downtrend"
        return "range"

    def _update_break_state(
        self,
        data: pd.DataFrame,
        i: int,
        bias: str,
        broken_trend: str | None,
        pre_break_extreme: float | None,
        new_extreme_seen: bool,
    ) -> tuple[str | None, float | None, bool]:
        cfg = self.cfg
        row = data.iloc[i]
        close = float(row["close"])
        ema = float(row["ema21"])

        start = max(0, i - cfg.swing_lookback)
        if bias == "uptrend":
            if broken_trend != "uptrend" and close < ema:
                return "uptrend", float(data.iloc[start:i]["high"].max()), False
            if broken_trend == "uptrend" and pre_break_extreme is not None and float(row["high"]) > pre_break_extreme:
                return broken_trend, pre_break_extreme, True
            if broken_trend == "uptrend" and close > ema:
                return None, None, False

        if bias == "downtrend":
            if broken_trend != "downtrend" and close > ema:
                return "downtrend", float(data.iloc[start:i]["low"].min()), False
            if broken_trend == "downtrend" and pre_break_extreme is not None and float(row["low"]) < pre_break_extreme:
                return broken_trend, pre_break_extreme, True
            if broken_trend == "downtrend" and close < ema:
                return None, None, False

        return broken_trend, pre_break_extreme, new_extreme_seen

    def _build_signal(
        self,
        data: pd.DataFrame,
        i: int,
        bias: str,
        broken_trend: str | None,
        new_extreme_seen: bool,
    ) -> dict[str, str] | None:
        cfg = self.cfg
        row = data.iloc[i]
        prev = data.iloc[i - 1]

        bullish_signal = float(row["close"]) > float(row["open"])
        bearish_signal = float(row["close"]) < float(row["open"])

        # Rule 3: in trading range, fade first breakout back into range.
        if bias == "range":
            upper = float(prev["range_high"]) if pd.notna(prev["range_high"]) else float(prev["high"])
            lower = float(prev["range_low"]) if pd.notna(prev["range_low"]) else float(prev["low"])
            if float(prev["high"]) > upper and float(row["close"]) < upper and bearish_signal:
                return {"direction": "short", "setup": "range_fakeout_short"}
            if float(prev["low"]) < lower and float(row["close"]) > lower and bullish_signal:
                return {"direction": "long", "setup": "range_fakeout_long"}
            return None

        # Rule 1/2: allow counter-trend only after break + new extreme + reversal signal.
        allow_counter_short = broken_trend == "uptrend" and new_extreme_seen
        allow_counter_long = broken_trend == "downtrend" and new_extreme_seen

        if bias == "uptrend":
            if self._two_leg_pullback_long(data, i) and bullish_signal:
                return {"direction": "long", "setup": "two_leg_pullback_long"}
            if self._trend_breakout_long(data, i) and bullish_signal:
                return {"direction": "long", "setup": "trend_breakout_long"}
            if allow_counter_short and self._bearish_reversal_bar(data, i):
                return {"direction": "short", "setup": "post_extreme_reversal_short"}

        if bias == "downtrend":
            if self._two_leg_pullback_short(data, i) and bearish_signal:
                return {"direction": "short", "setup": "two_leg_pullback_short"}
            if self._trend_breakout_short(data, i) and bearish_signal:
                return {"direction": "short", "setup": "trend_breakout_short"}
            if allow_counter_long and self._bullish_reversal_bar(data, i):
                return {"direction": "long", "setup": "post_extreme_reversal_long"}

        return None

    def _two_leg_pullback_long(self, data: pd.DataFrame, i: int) -> bool:
        cfg = self.cfg
        start = max(2, i - cfg.pullback_lookback)
        window = data.iloc[start : i + 1]
        lows = window["low"].to_numpy()
        if len(lows) < 6:
            return False

        local_mins = []
        for j in range(1, len(lows) - 1):
            if lows[j] <= lows[j - 1] and lows[j] <= lows[j + 1]:
                local_mins.append(j)
        if len(local_mins) < 2:
            return False

        ema_now = float(data.iloc[i]["ema21"])
        low_now = float(data.iloc[i]["low"])
        near_ema = abs(low_now - ema_now) / max(ema_now, 1e-9) <= 0.01
        return near_ema

    def _two_leg_pullback_short(self, data: pd.DataFrame, i: int) -> bool:
        cfg = self.cfg
        start = max(2, i - cfg.pullback_lookback)
        window = data.iloc[start : i + 1]
        highs = window["high"].to_numpy()
        if len(highs) < 6:
            return False

        local_maxes = []
        for j in range(1, len(highs) - 1):
            if highs[j] >= highs[j - 1] and highs[j] >= highs[j + 1]:
                local_maxes.append(j)
        if len(local_maxes) < 2:
            return False

        ema_now = float(data.iloc[i]["ema21"])
        high_now = float(data.iloc[i]["high"])
        near_ema = abs(high_now - ema_now) / max(ema_now, 1e-9) <= 0.01
        return near_ema

    @staticmethod
    def _trend_breakout_long(data: pd.DataFrame, i: int) -> bool:
        if i < 2:
            return False
        recent_high = float(data.iloc[i - 2 : i]["high"].max())
        return float(data.iloc[i]["high"]) > recent_high

    @staticmethod
    def _trend_breakout_short(data: pd.DataFrame, i: int) -> bool:
        if i < 2:
            return False
        recent_low = float(data.iloc[i - 2 : i]["low"].min())
        return float(data.iloc[i]["low"]) < recent_low

    @staticmethod
    def _bullish_reversal_bar(data: pd.DataFrame, i: int) -> bool:
        if i < 1:
            return False
        prev = data.iloc[i - 1]
        curr = data.iloc[i]
        return (
            float(curr["close"]) > float(curr["open"])
            and float(prev["close"]) < float(prev["open"])
            and float(curr["close"]) > float(prev["high"])
        )

    @staticmethod
    def _bearish_reversal_bar(data: pd.DataFrame, i: int) -> bool:
        if i < 1:
            return False
        prev = data.iloc[i - 1]
        curr = data.iloc[i]
        return (
            float(curr["close"]) < float(curr["open"])
            and float(prev["close"]) > float(prev["open"])
            and float(curr["close"]) < float(prev["low"])
        )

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

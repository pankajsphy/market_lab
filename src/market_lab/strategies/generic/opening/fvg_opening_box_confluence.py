"""
FVG + Opening Box confluence strategy on 5-minute candles.

Core idea:
- Build opening box from first 15 minutes after US open.
- Trigger long/short when either:
  1) two overlapping or consecutive same-side FVGs appear, or
  2) same-side FVG and engulfing appear together or within N candles.
- Entry on next candle open.
- Stop at opening-box boundary; target at fixed multiple of opening-box size.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Any

import pandas as pd

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord


@dataclass
class FVGOpeningBoxConfluenceConfig(StrategyConfig):
    us_open: time = field(default_factory=lambda: time(9, 30))
    market_close: time = field(default_factory=lambda: time(16, 0))
    box_duration_minutes: int = 15
    tf_minutes: int = 5
    post_box_window_minutes: int = 390
    max_fvg_engulfing_lag_bars: int = 4
    profit_box_multiple: float = 2.0


class FVGOpeningBoxConfluenceStrategy(Strategy):
    def __init__(self, config: FVGOpeningBoxConfluenceConfig | None = None) -> None:
        super().__init__(config or FVGOpeningBoxConfluenceConfig())

    @property
    def cfg(self) -> FVGOpeningBoxConfluenceConfig:
        return self.config  # type: ignore[return-value]

    def generate_signals(
        self,
        symbol: str,
        day_df: pd.DataFrame,
        timestamp_col: str,
    ) -> list[TradeRecord]:
        cfg = self.cfg
        if day_df is None or day_df.empty:
            return []

        day_df = day_df.sort_values(timestamp_col).reset_index(drop=True).copy()
        session_mask = day_df[timestamp_col].apply(
            lambda ts: cfg.us_open <= ts.time() <= cfg.market_close
        )
        day_df = day_df.loc[session_mask].reset_index(drop=True)
        if day_df.empty:
            return []

        bars_in_box = max(1, cfg.box_duration_minutes // cfg.tf_minutes)
        if len(day_df) < bars_in_box + 2:
            return []

        opening = day_df.iloc[:bars_in_box]
        box_high = float(opening["High"].max())
        box_low = float(opening["Low"].min())
        box_size = box_high - box_low
        if box_size <= 0:
            return []

        start_scan = bars_in_box
        bars_in_window = max(1, cfg.post_box_window_minutes // cfg.tf_minutes)
        end_scan = min(len(day_df), start_scan + bars_in_window)
        if start_scan >= end_scan:
            return []

        bullish_fvgs: list[dict[str, float]] = []
        bearish_fvgs: list[dict[str, float]] = []
        bullish_engulf_idx: list[int] = []
        bearish_engulf_idx: list[int] = []

        signal_dir: str | None = None
        signal_idx: int | None = None

        for i in range(start_scan, end_scan):
            if i >= 2:
                c0 = day_df.iloc[i - 2]
                c2 = day_df.iloc[i]

                c0_high = float(c0["High"])
                c0_low = float(c0["Low"])
                c2_low = float(c2["Low"])
                c2_high = float(c2["High"])

                # Verified equivalent to `market_lab.core.pd_array.
                # find_fair_value_gaps`'s 3-candle condition (Phase 5
                # consolidation) -- kept inline since this strategy's own
                # overlap/consecutive-gap and gap+engulfing confluence logic
                # is built directly on this per-triple `index`-keyed loop.
                if c2_low > c0_high:
                    bullish_fvgs.append({"index": i, "bottom": c0_high, "top": c2_low})
                if c2_high < c0_low:
                    bearish_fvgs.append({"index": i, "bottom": c2_high, "top": c0_low})

            if i >= 1:
                prev = day_df.iloc[i - 1]
                curr = day_df.iloc[i]
                if self._is_bullish_engulfing(prev, curr):
                    bullish_engulf_idx.append(i)
                if self._is_bearish_engulfing(prev, curr):
                    bearish_engulf_idx.append(i)

            if self._has_two_overlapping_or_consecutive_fvg(bullish_fvgs) or self._has_fvg_engulfing_confluence(
                bullish_fvgs, bullish_engulf_idx, cfg.max_fvg_engulfing_lag_bars
            ):
                signal_dir = "long"
                signal_idx = i
                break

            if self._has_two_overlapping_or_consecutive_fvg(bearish_fvgs) or self._has_fvg_engulfing_confluence(
                bearish_fvgs, bearish_engulf_idx, cfg.max_fvg_engulfing_lag_bars
            ):
                signal_dir = "short"
                signal_idx = i
                break

        if signal_dir is None or signal_idx is None:
            return []

        entry_idx = signal_idx + 1
        if entry_idx >= end_scan:
            return []

        entry_time = day_df.iloc[entry_idx][timestamp_col]
        entry_price = float(day_df.iloc[entry_idx]["Open"])

        if signal_dir == "long":
            stop_loss = box_low
            target_price = entry_price + cfg.profit_box_multiple * box_size
        else:
            stop_loss = box_high
            target_price = entry_price - cfg.profit_box_multiple * box_size

        for j in range(entry_idx + 1, end_scan):
            row = day_df.iloc[j]
            ts = row[timestamp_col]
            low = float(row["Low"])
            high = float(row["High"])

            if signal_dir == "long":
                if low <= stop_loss:
                    return [
                        self._close(
                            symbol=symbol,
                            direction=signal_dir,
                            entry_time=entry_time,
                            exit_time=ts,
                            entry_price=entry_price,
                            exit_price=stop_loss,
                            reason="stop",
                            stop_loss=stop_loss,
                            target_price=target_price,
                        )
                    ]
                if high >= target_price:
                    return [
                        self._close(
                            symbol=symbol,
                            direction=signal_dir,
                            entry_time=entry_time,
                            exit_time=ts,
                            entry_price=entry_price,
                            exit_price=target_price,
                            reason="target",
                            stop_loss=stop_loss,
                            target_price=target_price,
                        )
                    ]
            else:
                if high >= stop_loss:
                    return [
                        self._close(
                            symbol=symbol,
                            direction=signal_dir,
                            entry_time=entry_time,
                            exit_time=ts,
                            entry_price=entry_price,
                            exit_price=stop_loss,
                            reason="stop",
                            stop_loss=stop_loss,
                            target_price=target_price,
                        )
                    ]
                if low <= target_price:
                    return [
                        self._close(
                            symbol=symbol,
                            direction=signal_dir,
                            entry_time=entry_time,
                            exit_time=ts,
                            entry_price=entry_price,
                            exit_price=target_price,
                            reason="target",
                            stop_loss=stop_loss,
                            target_price=target_price,
                        )
                    ]

        final_idx = end_scan - 1
        final_ts = day_df.iloc[final_idx][timestamp_col]
        final_close = float(day_df.iloc[final_idx]["Close"])
        return [
            self._close(
                symbol=symbol,
                direction=signal_dir,
                entry_time=entry_time,
                exit_time=final_ts,
                entry_price=entry_price,
                exit_price=final_close,
                reason="window_close",
                stop_loss=stop_loss,
                target_price=target_price,
            )
        ]

    @staticmethod
    def _has_two_overlapping_or_consecutive_fvg(events: list[dict[str, float]]) -> bool:
        if len(events) < 2:
            return False
        prev = events[-2]
        last = events[-1]

        consecutive = int(last["index"]) == int(prev["index"]) + 1
        overlap_bottom = max(float(last["bottom"]), float(prev["bottom"]))
        overlap_top = min(float(last["top"]), float(prev["top"]))
        overlapping = overlap_bottom <= overlap_top
        return consecutive or overlapping

    @staticmethod
    def _has_fvg_engulfing_confluence(
        fvg_events: list[dict[str, float]],
        engulfing_indices: list[int],
        max_lag_bars: int,
    ) -> bool:
        if not fvg_events or not engulfing_indices:
            return False
        fvg_idx = int(fvg_events[-1]["index"])
        engulf_idx = int(engulfing_indices[-1])
        return abs(fvg_idx - engulf_idx) <= max_lag_bars

    @staticmethod
    def _is_bullish_engulfing(prev: pd.Series, curr: pd.Series) -> bool:
        prev_open = float(prev["Open"])
        prev_close = float(prev["Close"])
        curr_open = float(curr["Open"])
        curr_close = float(curr["Close"])
        return (
            curr_close > curr_open
            and prev_close < prev_open
            and curr_open < prev_close
            and curr_close > prev_open
        )

    @staticmethod
    def _is_bearish_engulfing(prev: pd.Series, curr: pd.Series) -> bool:
        prev_open = float(prev["Open"])
        prev_close = float(prev["Close"])
        curr_open = float(curr["Open"])
        curr_close = float(curr["Close"])
        return (
            curr_close < curr_open
            and prev_close > prev_open
            and curr_open > prev_close
            and curr_close < prev_open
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

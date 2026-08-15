"""
base.py – Shared dataclasses and abstract base class for all strategies.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class TradeRecord:
    """Single completed trade."""
    symbol: str
    direction: str          # 'long' | 'short'
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    pnl: float
    reason: str             # 'stop' | 'target' | 'window_close'
    stop_loss: float | None = None
    target_price: float | None = None

    @property
    def is_winner(self) -> bool:
        return self.pnl > 0


@dataclass
class StrategyConfig:
    """
    Minimal config every strategy must carry.
    Subclasses add their own fields.
    """
    take_profit_multiple: float = 2.0
    stop_loss_at_box: bool = True


class Strategy(abc.ABC):
    """
    Abstract base class for all strategies.

    Subclasses implement exactly one of:
    - generate_signals()      per-day intraday strategies (5m, 15m, 1h bars)
    - generate_signals_full() full-series strategies that need indicator history
                              computed across the whole date range (daily bars)
    """

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(
        self,
        symbol: str,
        day_df: Any,                # pd.DataFrame, typed loosely to avoid circular import
        timestamp_col: str,
    ) -> list[TradeRecord]:
        """
        Per-day signal generation for intraday strategies.
        Override for strategies that operate on sub-daily bars.
        Default returns an empty list (daily strategies override
        generate_signals_full instead).
        """
        return []

    def generate_signals_full(
        self,
        symbol: str,
        df: Any,                    # full-range pd.DataFrame sorted by DatetimeIndex
    ) -> list[TradeRecord]:
        """
        Full-series signal generation.
        Override for strategies that need indicator history across the full
        date range (e.g. Bollinger Bands computed on daily bars).
        Default: delegates to generate_signals once per trading day.
        """
        df = df.copy()
        df["_Date"] = df.index.date
        records: list[TradeRecord] = []
        for _, day_df in df.groupby("_Date"):
            day_df = day_df.drop(columns=["_Date"]).copy().reset_index()
            ts_col = str(day_df.columns[0])
            records.extend(self.generate_signals(symbol, day_df, ts_col))
        return records

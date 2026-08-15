"""
backtest.py – Generic backtesting engine.

BacktestEngine can run any Strategy subclass across one or more symbols
and date ranges.  It also provides a grid_search() method for parameter
sweeps.

Usage
-----
from market_lab.strategies import OpeningBoxStrategy, OpeningBoxConfig
from market_lab.strategies.core.backtest import BacktestConfig, BacktestEngine

config = BacktestConfig(
    symbols=["AAPL", "MRVL"],
    start_date="2026-05-01",
    end_date="2026-06-25",
)
strategy = OpeningBoxStrategy(OpeningBoxConfig(take_profit_multiple=2.0))
engine = BacktestEngine(config)
result = engine.run(strategy)
print(result.metrics)

# Grid search
from dataclasses import asdict
import pandas as pd

grid_result = engine.grid_search(
    strategy_class=OpeningBoxStrategy,
    base_config=OpeningBoxConfig(),
    param_grid={
        "take_profit_multiple":    [1.0, 1.5, 2.0, 2.5],
        "wick_ratio_threshold":    [0.4, 0.5, 0.6],
        "post_box_window_minutes": [60, 90, 120],
    },
)
print(grid_result.head(10))
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, asdict
from itertools import product
from typing import Any, Type

import pandas as pd
import pytz

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord
from market_lab.strategies.generic_data_legacy.utils import fetch_ohlcv, summarise_trades


# ---------------------------------------------------------------------------
# Configuration and result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class BacktestConfig:
    """Run-level configuration shared across all strategy runs."""
    symbols: list[str]
    start_date: str
    end_date: str
    interval: str = "5m"
    timezone: Any = field(default_factory=lambda: pytz.timezone("America/New_York"))


@dataclass
class BacktestResult:
    """Outcome of a single backtest run."""
    trades: pd.DataFrame                  # one row per TradeRecord
    metrics: dict[str, float | int]       # aggregate stats
    symbol_metrics: dict[str, dict]       # per-symbol breakdown

    def __repr__(self) -> str:
        n = self.metrics.get("n_trades", 0)
        pnl = self.metrics.get("total_pnl", 0)
        wr = self.metrics.get("win_rate", 0)
        return f"<BacktestResult trades={n} total_pnl={pnl:.4f} win_rate={wr:.1f}%>"


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class BacktestEngine:
    """
    Runs a Strategy over historical data for one or more symbols.

    Parameters
    ----------
    config : BacktestConfig
        Symbols, date range, and data parameters.
    """

    def __init__(self, config: BacktestConfig) -> None:
        self.config = config

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, strategy: Strategy) -> BacktestResult:
        """
        Execute the strategy across all configured symbols and dates.

        Returns
        -------
        BacktestResult containing all trades, aggregate and per-symbol metrics.
        """
        all_records: list[TradeRecord] = []
        symbol_metrics: dict[str, dict] = {}

        for symbol in self.config.symbols:
            data = fetch_ohlcv(
                symbol,
                self.config.start_date,
                self.config.end_date,
                interval=self.config.interval,
                tz=self.config.timezone,
            )
            if data.empty:
                symbol_metrics[symbol] = summarise_trades(pd.DataFrame())
                continue

            records = self._run_symbol(strategy, symbol, data)
            all_records.extend(records)
            sym_df = self._records_to_df(records)
            symbol_metrics[symbol] = summarise_trades(sym_df)

        trades_df = self._records_to_df(all_records)
        return BacktestResult(
            trades=trades_df,
            metrics=summarise_trades(trades_df),
            symbol_metrics=symbol_metrics,
        )

    def grid_search(
        self,
        strategy_class: Type[Strategy],
        base_config: StrategyConfig,
        param_grid: dict[str, list],
        sort_by: str = "profit_factor",
    ) -> pd.DataFrame:
        """
        Run a full parameter sweep and return a DataFrame ranked by `sort_by`.

        Parameters
        ----------
        strategy_class : Strategy subclass to instantiate for each combo.
        base_config    : Config instance whose fields will be overridden per combo.
        param_grid     : Dict mapping config field name → list of values to try.
        sort_by        : Metric column name to sort results by (descending).

        Returns
        -------
        pd.DataFrame with one row per parameter combination + metric columns.
        """
        keys = list(param_grid.keys())
        rows: list[dict] = []

        for combo in product(*[param_grid[k] for k in keys]):
            # Build a config copy with overridden fields
            cfg = copy.copy(base_config)
            for key, value in zip(keys, combo):
                setattr(cfg, key, value)

            strategy = strategy_class(cfg)
            result = self.run(strategy)
            row = dict(zip(keys, combo)) | result.metrics
            rows.append(row)

        df = pd.DataFrame(rows)
        if sort_by in df.columns:
            df = df.sort_values(sort_by, ascending=False)
        return df.reset_index(drop=True)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _run_symbol(
        self,
        strategy: Strategy,
        symbol: str,
        data: pd.DataFrame,
    ) -> list[TradeRecord]:
        """Drive the strategy through the full data series for one symbol."""
        return strategy.generate_signals_full(symbol, data.sort_index())

    @staticmethod
    def _records_to_df(records: list[TradeRecord]) -> pd.DataFrame:
        if not records:
            return pd.DataFrame()
        return pd.DataFrame(
            [
                {
                    "symbol":      r.symbol,
                    "direction":   r.direction,
                    "entry_time":  r.entry_time,
                    "exit_time":   r.exit_time,
                    "entry_price": r.entry_price,
                    "exit_price":  r.exit_price,
                    "pnl":         r.pnl,
                    "reason":      r.reason,
                    "stop_loss":   r.stop_loss,
                    "target_price": r.target_price,
                }
                for r in records
            ]
        )

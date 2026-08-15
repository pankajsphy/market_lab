"""Core abstractions and engine for trading strategies."""

from market_lab.strategies.core.base import Strategy, StrategyConfig, TradeRecord
from market_lab.strategies.core.backtest import BacktestConfig, BacktestEngine, BacktestResult

__all__ = [
    "Strategy",
    "StrategyConfig",
    "TradeRecord",
    "BacktestConfig",
    "BacktestEngine",
    "BacktestResult",
]

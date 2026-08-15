"""Dedicated trade plotting helpers per strategy.

These wrappers centralize strategy-specific defaults (interval + context window)
and route to `plot_trade_with_patterns`.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from market_lab.asx.plot_trade_patterns import plot_trade_with_patterns


# Strategy display name -> plotting defaults used across notebooks/tools.
STRATEGY_PLOT_DEFAULTS: dict[str, dict[str, Any]] = {
    "Opening Box": {"interval": "5m", "pre_minutes": 180, "post_minutes": 120},
    "Double Bollinger": {"interval": "1d", "pre_minutes": 60 * 24 * 40, "post_minutes": 60 * 24 * 20},
    "Bollinger Directed": {"interval": "1d", "pre_minutes": 60 * 24 * 40, "post_minutes": 60 * 24 * 20},
    "Quick Flip Scalper": {"interval": "5m", "pre_minutes": 120, "post_minutes": 120},
    "FVG Scalping": {"interval": "1m", "pre_minutes": 45, "post_minutes": 30},
    "FVG Day Trade": {"interval": "5m", "pre_minutes": 90, "post_minutes": 60},
    "FVG Opening Box Confluence": {"interval": "5m", "pre_minutes": 180, "post_minutes": 120},
    "Price Action Reversal Breakout": {"interval": "15m", "pre_minutes": 240, "post_minutes": 180},
}


def _plot(
    strategy_name: str,
    symbol: str,
    trade: pd.Series | dict,
    interval: str | None = None,
    pre_minutes: int | None = None,
    post_minutes: int | None = None,
    title_prefix: str = "",
    show: bool = True,
    save_path: str | None = None,
):
    defaults = STRATEGY_PLOT_DEFAULTS[strategy_name]
    return plot_trade_with_patterns(
        symbol=symbol,
        trade=trade,
        interval=interval or defaults["interval"],
        pre_minutes=pre_minutes if pre_minutes is not None else defaults["pre_minutes"],
        post_minutes=post_minutes if post_minutes is not None else defaults["post_minutes"],
        strategy_name=strategy_name,
        title_prefix=title_prefix or f"{strategy_name} | ",
        show=show,
        save_path=save_path,
    )


def plot_trade_for_strategy(
    strategy_name: str,
    symbol: str,
    trade: pd.Series | dict,
    interval: str | None = None,
    pre_minutes: int | None = None,
    post_minutes: int | None = None,
    title_prefix: str = "",
    show: bool = True,
    save_path: str | None = None,
):
    if strategy_name not in STRATEGY_PLOT_DEFAULTS:
        available = ", ".join(sorted(STRATEGY_PLOT_DEFAULTS.keys()))
        raise KeyError(f"Unknown strategy '{strategy_name}'. Available: {available}")
    return _plot(
        strategy_name=strategy_name,
        symbol=symbol,
        trade=trade,
        interval=interval,
        pre_minutes=pre_minutes,
        post_minutes=post_minutes,
        title_prefix=title_prefix,
        show=show,
        save_path=save_path,
    )


def plot_opening_box_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("Opening Box", symbol=symbol, trade=trade, **kwargs)


def plot_double_bollinger_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("Double Bollinger", symbol=symbol, trade=trade, **kwargs)


def plot_bollinger_directed_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("Bollinger Directed", symbol=symbol, trade=trade, **kwargs)


def plot_quick_flip_scalper_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("Quick Flip Scalper", symbol=symbol, trade=trade, **kwargs)


def plot_fvg_scalping_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("FVG Scalping", symbol=symbol, trade=trade, **kwargs)


def plot_fvg_day_trade_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("FVG Day Trade", symbol=symbol, trade=trade, **kwargs)


def plot_fvg_opening_box_confluence_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("FVG Opening Box Confluence", symbol=symbol, trade=trade, **kwargs)


def plot_price_action_reversal_breakout_trade(symbol: str, trade: pd.Series | dict, **kwargs):
    return _plot("Price Action Reversal Breakout", symbol=symbol, trade=trade, **kwargs)

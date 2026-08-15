"""Central strategy registry for discovery, wiring, and UI integration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Type

from market_lab.strategies.core.base import Strategy
from market_lab.strategies.generic.fvg import FVGDayTradeConfig, FVGDayTradeStrategy
from market_lab.strategies.generic.fvg import FVGScalpingConfig, FVGScalpingStrategy
from market_lab.strategies.generic.fvg import (
    QuantifiedFVGEngulfingConfig,
    QuantifiedFVGEngulfingStrategy,
)
from market_lab.strategies.generic.opening import FVGOpeningBoxConfluenceConfig, FVGOpeningBoxConfluenceStrategy
from market_lab.strategies.generic.opening import OpeningBoxConfig, OpeningBoxStrategy
from market_lab.strategies.generic.opening import QuickFlipScalperConfig, QuickFlipScalperStrategy
from market_lab.strategies.generic.price_action import (
    PriceActionReversalBreakoutConfig,
    PriceActionReversalBreakoutStrategy,
)
from market_lab.strategies.generic.volatility import BollingerDirectedConfig, BollingerDirectedStrategy
from market_lab.strategies.generic.volatility import DoubleBollingerConfig, DoubleBollingerStrategy


@dataclass(frozen=True)
class StrategyDefinition:
    name: str
    strategy_class: Type[Strategy]
    config_class: type
    default_interval: str
    notes: str


STRATEGY_REGISTRY: dict[str, StrategyDefinition] = {
    "opening_box": StrategyDefinition(
        name="Opening Box",
        strategy_class=OpeningBoxStrategy,
        config_class=OpeningBoxConfig,
        default_interval="5m",
        notes="Opening-range rejection and breakout-pullback strategy.",
    ),
    "double_bollinger": StrategyDefinition(
        name="Double Bollinger",
        strategy_class=DoubleBollingerStrategy,
        config_class=DoubleBollingerConfig,
        default_interval="1d",
        notes="Dual-band reversal/breakout strategy.",
    ),
    "bollinger_directed": StrategyDefinition(
        name="Bollinger Directed",
        strategy_class=BollingerDirectedStrategy,
        config_class=BollingerDirectedConfig,
        default_interval="1d",
        notes="Pine-style Bollinger crossover/crossunder stop-entry strategy with direction control.",
    ),
    "quick_flip_scalper": StrategyDefinition(
        name="Quick Flip Scalper",
        strategy_class=QuickFlipScalperStrategy,
        config_class=QuickFlipScalperConfig,
        default_interval="5m",
        notes="Opening-box manipulation and reversal strategy.",
    ),
    "fvg_scalping": StrategyDefinition(
        name="FVG Scalping",
        strategy_class=FVGScalpingStrategy,
        config_class=FVGScalpingConfig,
        default_interval="1m",
        notes="Intraday fair-value-gap retest with engulfing confirmation.",
    ),
    "fvg_day_trade": StrategyDefinition(
        name="FVG Day Trade",
        strategy_class=FVGDayTradeStrategy,
        config_class=FVGDayTradeConfig,
        default_interval="5m",
        notes="Session fair-value-gap day strategy on 5m bars.",
    ),
    "quantified_fvg_engulfing": StrategyDefinition(
        name="Quantified FVG Engulfing",
        strategy_class=QuantifiedFVGEngulfingStrategy,
        config_class=QuantifiedFVGEngulfingConfig,
        default_interval="15m",
        notes="Threshold strategy using ATR-normalized bullish/bearish FVG and engulfing values for directional entries.",
    ),
    "fvg_opening_box_confluence": StrategyDefinition(
        name="FVG Opening Box Confluence",
        strategy_class=FVGOpeningBoxConfluenceStrategy,
        config_class=FVGOpeningBoxConfluenceConfig,
        default_interval="5m",
        notes="Opening-box anchored strategy using FVG overlap/consecutive and engulfing confluence.",
    ),
    "price_action_reversal_breakout": StrategyDefinition(
        name="Price Action Reversal Breakout",
        strategy_class=PriceActionReversalBreakoutStrategy,
        config_class=PriceActionReversalBreakoutConfig,
        default_interval="15m",
        notes="EMA-anchored price-action strategy with trend continuation breakouts, range fakeout fades, and post-trend-break reversal gating.",
    ),
}


def list_strategies() -> list[StrategyDefinition]:
    return list(STRATEGY_REGISTRY.values())


def get_strategy_definition(key: str) -> StrategyDefinition:
    if key not in STRATEGY_REGISTRY:
        available = ", ".join(sorted(STRATEGY_REGISTRY.keys()))
        raise KeyError(f"Unknown strategy '{key}'. Available: {available}")
    return STRATEGY_REGISTRY[key]


def build_strategy(key: str, **config_overrides: Any) -> Strategy:
    definition = get_strategy_definition(key)
    cfg = definition.config_class(**config_overrides)
    return definition.strategy_class(cfg)

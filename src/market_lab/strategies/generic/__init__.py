"""Concrete strategy implementations."""

from market_lab.strategies.generic.fvg import FVGDayTradeConfig, FVGDayTradeStrategy
from market_lab.strategies.generic.fvg import FVGScalpingConfig, FVGScalpingStrategy
from market_lab.strategies.generic.fvg import QuantifiedFVGEngulfingConfig, QuantifiedFVGEngulfingStrategy
from market_lab.strategies.generic.opening import FVGOpeningBoxConfluenceConfig, FVGOpeningBoxConfluenceStrategy
from market_lab.strategies.generic.opening import OpeningBoxConfig, OpeningBoxStrategy
from market_lab.strategies.generic.opening import QuickFlipScalperConfig, QuickFlipScalperStrategy
from market_lab.strategies.generic.price_action import (
    PriceActionReversalBreakoutConfig,
    PriceActionReversalBreakoutStrategy,
)
from market_lab.strategies.generic.volatility import BollingerDirectedConfig, BollingerDirectedStrategy
from market_lab.strategies.generic.volatility import DoubleBollingerConfig, DoubleBollingerStrategy

__all__ = [
    "OpeningBoxConfig",
    "OpeningBoxStrategy",
    "DoubleBollingerConfig",
    "DoubleBollingerStrategy",
    "BollingerDirectedConfig",
    "BollingerDirectedStrategy",
    "QuickFlipScalperConfig",
    "QuickFlipScalperStrategy",
    "FVGOpeningBoxConfluenceConfig",
    "FVGOpeningBoxConfluenceStrategy",
    "FVGScalpingConfig",
    "FVGScalpingStrategy",
    "QuantifiedFVGEngulfingConfig",
    "QuantifiedFVGEngulfingStrategy",
    "FVGDayTradeConfig",
    "FVGDayTradeStrategy",
    "PriceActionReversalBreakoutConfig",
    "PriceActionReversalBreakoutStrategy",
]

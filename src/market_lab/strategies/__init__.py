"""market_lab.strategies package (generic strategy families).

Preferred structure:
- market_lab.strategies.core
- market_lab.strategies.generic_data_legacy
- market_lab.strategies.generic
- market_lab.strategies.registry
"""

from market_lab.strategies.core import (
    BacktestConfig,
    BacktestEngine,
    BacktestResult,
    Strategy,
    StrategyConfig,
    TradeRecord,
)
from market_lab.strategies.registry import (
    STRATEGY_REGISTRY,
    StrategyDefinition,
    build_strategy,
    get_strategy_definition,
    list_strategies,
)
from market_lab.strategies.generic import (
    BollingerDirectedConfig,
    BollingerDirectedStrategy,
    DoubleBollingerConfig,
    DoubleBollingerStrategy,
    FVGDayTradeConfig,
    FVGDayTradeStrategy,
    FVGOpeningBoxConfluenceConfig,
    FVGOpeningBoxConfluenceStrategy,
    FVGScalpingConfig,
    FVGScalpingStrategy,
    OpeningBoxConfig,
    OpeningBoxStrategy,
    PriceActionReversalBreakoutConfig,
    PriceActionReversalBreakoutStrategy,
    QuantifiedFVGEngulfingConfig,
    QuantifiedFVGEngulfingStrategy,
    QuickFlipScalperConfig,
    QuickFlipScalperStrategy,
)

__all__ = [
    "TradeRecord",
    "StrategyConfig",
    "Strategy",
    "OpeningBoxConfig",
    "OpeningBoxStrategy",
    "DoubleBollingerConfig",
    "DoubleBollingerStrategy",
    "BollingerDirectedConfig",
    "BollingerDirectedStrategy",
    "QuickFlipScalperConfig",
    "QuickFlipScalperStrategy",
    "FVGScalpingConfig",
    "FVGScalpingStrategy",
    "FVGDayTradeConfig",
    "FVGDayTradeStrategy",
    "FVGOpeningBoxConfluenceConfig",
    "FVGOpeningBoxConfluenceStrategy",
    "QuantifiedFVGEngulfingConfig",
    "QuantifiedFVGEngulfingStrategy",
    "PriceActionReversalBreakoutConfig",
    "PriceActionReversalBreakoutStrategy",
    "BacktestConfig",
    "BacktestResult",
    "BacktestEngine",
    "StrategyDefinition",
    "STRATEGY_REGISTRY",
    "list_strategies",
    "get_strategy_definition",
    "build_strategy",
]

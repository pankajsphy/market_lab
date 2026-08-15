# Trading Strategies Architecture

This package now follows a layered structure for readability and maintainability:

- `trading_strategies/core/`: shared abstractions and backtest engine exports
- `trading_strategies/data/`: market-data and analytics helpers
- `trading_strategies/strategies/`: concrete strategy exports
- `trading_strategies/registry.py`: central strategy discovery and builder

## Why this structure

- Easier navigation: common pieces are separated from strategy-specific logic.
- Cleaner integrations: notebooks/services can use `registry.py` for dynamic strategy selection.

## Recommended import style

```python
from trading_strategies.core import BacktestConfig, BacktestEngine
from trading_strategies.strategies import FVGScalpingConfig, FVGScalpingStrategy
from trading_strategies.registry import build_strategy, list_strategies
```

## Incremental migration plan

1. Use `core`, `data`, `strategies`, and `registry` in all code.
2. Keep implementation files under `strategies/opening`, `strategies/volatility`, and `strategies/fvg`.
3. Add unit tests per strategy module.

## Strategy subpackages

- `trading_strategies/strategies/opening/`: `OpeningBoxStrategy`, `QuickFlipScalperStrategy`
- `trading_strategies/strategies/volatility/`: `DoubleBollingerStrategy`
- `trading_strategies/strategies/fvg/`: `FVGScalpingStrategy`, `FVGDayTradeStrategy`

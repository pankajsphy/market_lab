# trading_strategies

Intraday rule-based trading strategy library.  
Strategies are self-contained, configurable with dataclasses, and run against historical data through a generic `BacktestEngine`.

---

## Folder structure

```
trading_strategies/
├── __init__.py                     # Public re-exports
├── core/                           # Shared base/backtest exports
├── data/                           # Data/metrics helper exports
├── strategies/                     # Concrete strategies
│   ├── opening/                    # OpeningBox + QuickFlipScalper
│   ├── volatility/                 # DoubleBollinger
│   └── fvg/                        # FVGScalping + FVGDayTrade
└── registry.py                     # Strategy registry + builder
```

Legacy shim modules were removed as part of the strict migration to `core`, `data`, and `strategies` import paths.

Core implementation modules now live in:

- `trading_strategies/core/base.py`
- `trading_strategies/core/backtest.py`
- `trading_strategies/data/utils.py`

---

## Quick start

```python
import sys
sys.path.insert(0, ".")   # run from the project root

from trading_strategies import (
    OpeningBoxConfig,
    OpeningBoxStrategy,
    BacktestConfig,
    BacktestEngine,
)

config = BacktestConfig(
    symbols=["AAPL", "MRVL"],
    start_date="2026-05-01",
    end_date="2026-06-25",
)
strategy = OpeningBoxStrategy(OpeningBoxConfig(take_profit_multiple=2.0))
engine   = BacktestEngine(config)
result   = engine.run(strategy)

print(result)                  # <BacktestResult trades=N ...>
print(result.trades)           # full trade log as DataFrame
print(result.metrics)          # aggregate metrics dict
print(result.symbol_metrics)   # per-symbol breakdown
```

---

## Core concepts

### `TradeRecord` (`base.py`)

Immutable dataclass representing a single completed trade.

| Field | Type | Description |
|---|---|---|
| `symbol` | `str` | Ticker, e.g. `"AAPL"` |
| `direction` | `str` | `"long"` or `"short"` |
| `entry_time` | `datetime` | Bar timestamp at entry |
| `exit_time` | `datetime` | Bar timestamp at exit |
| `entry_price` | `float` | Fill price on entry |
| `exit_price` | `float` | Fill price on exit |
| `pnl` | `float` | Profit / loss (positive = winner) |
| `reason` | `str` | `"stop"`, `"target"`, or `"window_close"` |

### `StrategyConfig` (`base.py`)

Base dataclass every strategy config inherits from.

| Field | Default | Description |
|---|---|---|
| `take_profit_multiple` | `2.0` | Target distance as multiples of box height |
| `stop_loss_at_box` | `True` | Stop at box boundary vs one box-height from entry |

### `Strategy` (`base.py`)

Abstract base class.  Subclasses implement one method:

```python
def generate_signals(
    self,
    symbol: str,
    day_df: pd.DataFrame,   # single day, reset-indexed
    timestamp_col: str,
) -> list[TradeRecord]: ...
```

`BacktestEngine` calls this once per trading day per symbol.  The method is stateless — the engine handles all data loading and day grouping.

---

## Strategies

For a maintained list of all implemented strategies, see [`STRATEGIES.md`](./STRATEGIES.md).

Validate catalog/registry consistency:

```bash
PYTHONPATH=. python trading_strategies/scripts/validate_strategy_catalog.py
```

### Opening-Box (`opening_box.py`)

Trades intraday reactions around the US opening-hour range.  
Full rule set is documented in [`trading_strategy.md`](../trading_strategy.md).

#### `OpeningBoxConfig`

Extends `StrategyConfig` with:

| Field | Default | Description |
|---|---|---|
| `us_open` | `time(9, 30)` | US session open (Eastern Time) |
| `box_duration_minutes` | `60` | Length of the opening-hour box |
| `tf_minutes` | `5` | Bar timeframe in minutes |
| `post_box_window_minutes` | `120` | Max scan time after box closes |
| `wick_ratio_threshold` | `0.5` | Min wick-to-range ratio for rejection candles |
| `close_distance_pct` | `0.10` | Min close distance from level as % of box height |

#### Entry logic

| Condition | Direction |
|---|---|
| Bearish rejection at `box_high` (price inside box) | Short |
| Bullish rejection at `box_low` (price inside box) | Long |
| Close breaks above `box_high` → pullback bullish rejection at `box_high` | Long |
| Close breaks below `box_low` → pullback bearish rejection at `box_low` | Short |

Breakout is invalidated if price re-enters the box past the midline before the pullback triggers.

#### Exit logic

- **Stop**: touched box boundary (or one box-height from entry if `stop_loss_at_box=False`)
- **Target**: `entry ± take_profit_multiple × box_height`
- **Window close**: position still open on last bar of execution window

---

## Backtesting

### `BacktestConfig`

| Field | Default | Description |
|---|---|---|
| `symbols` | — | List of ticker strings |
| `start_date` | — | ISO date string, e.g. `"2026-05-01"` |
| `end_date` | — | ISO date string, e.g. `"2026-06-25"` |
| `interval` | `"5m"` | Bar interval for `yfinance.download` |
| `timezone` | `America/New_York` | Target timezone for the data index |

### `BacktestResult`

| Attribute | Type | Description |
|---|---|---|
| `trades` | `pd.DataFrame` | All `TradeRecord` fields as columns |
| `metrics` | `dict` | Aggregate stats across all symbols |
| `symbol_metrics` | `dict[str, dict]` | Same stats broken down per symbol |

Metrics keys: `n_trades`, `total_pnl`, `win_rate`, `profit_factor`, `max_drawdown`.

### Single run

```python
result = engine.run(strategy)
```

### Grid search

```python
grid_df = engine.grid_search(
    strategy_class=OpeningBoxStrategy,
    base_config=OpeningBoxConfig(),
    param_grid={
        "take_profit_multiple":    [1.0, 1.5, 2.0, 2.5, 3.0],
        "wick_ratio_threshold":    [0.4, 0.5, 0.6],
        "close_distance_pct":      [0.05, 0.10, 0.15],
        "post_box_window_minutes": [60, 90, 120],
    },
    sort_by="profit_factor",   # default
)
print(grid_df.head(10))
```

`grid_search` returns a `pd.DataFrame` with one row per parameter combination plus all metric columns, sorted by `sort_by` descending.

---

## Utilities (`data/utils.py`)

### `fetch_ohlcv`

```python
from trading_strategies.data import fetch_ohlcv

df = fetch_ohlcv("AAPL", start="2026-05-01", end="2026-06-25", interval="5m")
```

Downloads bars from Yahoo Finance, flattens MultiIndex columns, and converts the index to the target timezone.

### `summarise_trades`

```python
from trading_strategies.data import summarise_trades

metrics = summarise_trades(trades_df)
# {'n_trades': 11, 'total_pnl': 3.07, 'win_rate': 45.5, 'profit_factor': 1.42, 'max_drawdown': -0.84}
```

---

## Adding a new strategy

1. Create `trading_strategies/my_strategy.py`.
2. Define a `MyStrategyConfig(StrategyConfig)` dataclass with the strategy's parameters.
3. Implement `MyStrategy(Strategy)` and override `generate_signals`.
4. Export both from `__init__.py`.
5. Pass `MyStrategy(MyStrategyConfig(...))` directly to `BacktestEngine.run()`.

```python
# trading_strategies/my_strategy.py
from dataclasses import dataclass
from trading_strategies.core import Strategy, StrategyConfig, TradeRecord
import pandas as pd

@dataclass
class MyStrategyConfig(StrategyConfig):
    my_param: float = 1.0

class MyStrategy(Strategy):
    def generate_signals(self, symbol, day_df, timestamp_col) -> list[TradeRecord]:
        ...
        return trades
```

---

## Notes

- Yahoo Finance 5-minute intraday data is only available for approximately the last 60 days.  Use daily bars (`interval="1d"`) for longer historical tests.
- Results on short date ranges should be treated as statistically weak.  Use `grid_search` with out-of-sample periods to reduce overfitting.
- The engine allows multiple entries per day (one active position at a time).

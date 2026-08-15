# Strategy Catalog

This page tracks all implemented strategies in the `trading_strategies` framework.

Source of truth:
- Runtime registry: `trading_strategies/registry.py`
- Strategy implementations: `trading_strategies/strategies/**`

## Implemented Strategies

| Registry Key | Name | Class | Config | Default Interval | Summary |
|---|---|---|---|---|---|
| `opening_box` | Opening Box | `OpeningBoxStrategy` | `OpeningBoxConfig` | `5m` | Opening-range rejection plus breakout-pullback entries with box-based risk/target handling. |
| `double_bollinger` | Double Bollinger | `DoubleBollingerStrategy` | `DoubleBollingerConfig` | `1d` | Dual Bollinger-band reversal and breakout logic with swing-level context and type-2 confirmations. |
| `bollinger_directed` | Bollinger Directed | `BollingerDirectedStrategy` | `BollingerDirectedConfig` | `1d` | Pine-style Bollinger crossover/crossunder stop-entry strategy with long/short direction gating and OCA-style pending order cancellation. |
| `quick_flip_scalper` | Quick Flip Scalper | `QuickFlipScalperStrategy` | `QuickFlipScalperConfig` | `5m` | Opening-box manipulation/reversal scalp strategy for early session intraday windows. |
| `fvg_scalping` | FVG Scalping | `FVGScalpingStrategy` | `FVGScalpingConfig` | `1m` | Intraday FVG retest strategy with engulfing confirmation and fixed-R risk model. |
| `fvg_day_trade` | FVG Day Trade | `FVGDayTradeStrategy` | `FVGDayTradeConfig` | `5m` | Session FVG day-trading approach anchored to opening key levels with retest entries. |
| `quantified_fvg_engulfing` | Quantified FVG Engulfing | `QuantifiedFVGEngulfingStrategy` | `QuantifiedFVGEngulfingConfig` | `15m` | ATR-normalized pattern-strength strategy: if bullish FVG/engulfing values pass thresholds (or bullish score passes threshold) it enters long, and vice versa for bearish signals. |
| `fvg_opening_box_confluence` | FVG Opening Box Confluence | `FVGOpeningBoxConfluenceStrategy` | `FVGOpeningBoxConfluenceConfig` | `5m` | Opening-box anchored confluence strategy using overlapping/consecutive FVG signals and same-side engulfing confirmation windows. |
| `price_action_reversal_breakout` | Price Action Reversal Breakout | `PriceActionReversalBreakoutStrategy` | `PriceActionReversalBreakoutConfig` | `15m` | Price-action strategy from trend/range rules: with-trend two-leg pullback and breakout entries, range fakeout fades, and counter-trend reversals only after break-plus-new-extreme confirmation. |

## Quick Registry Usage

```python
from trading_strategies.registry import list_strategies, build_strategy

for d in list_strategies():
    print(d.name, d.default_interval)

s = build_strategy("bollinger_directed", length=20, mult=2.0, direction=0)
print(type(s).__name__)
```

## Maintenance Notes

- When adding a strategy, update:
  - `trading_strategies/strategies/<domain>/...`
  - `trading_strategies/strategies/__init__.py`
  - `trading_strategies/registry.py`
  - `trading_strategies/__init__.py`
  - this file (`trading_strategies/STRATEGIES.md`)

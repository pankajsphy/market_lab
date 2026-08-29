# Strategy Catalog

Every trading strategy and setup implemented in `market_lab`, across both
of its trading-logic families (see `README.md`'s "Two strategy families,
one registry, not one engine" for why they're listed together but run
through two different engines).

Source of truth: `market_lab.strategies.registry` (`STRATEGY_REGISTRY`,
`SETUP_REGISTRY`, `list_all_trading_logic()`). This table is generated from
that registry, not hand-maintained separately — `scripts/validate_strategy_catalog.py`
checks the two stay in sync.

## Generic strategies (`market_lab.strategies.generic`, 9)

Built on `Strategy`/`StrategyConfig` → `core.backtest.BacktestEngine` (with
`grid_search()` parameter sweeps). Backtested with
`market_lab.strategies.generic_data_legacy.utils.fetch_ohlcv` (yfinance,
capitalized OHLCV columns).

| Registry Key | Name | Class | Config | Default Interval | Summary |
|---|---|---|---|---|---|
| `opening_box` | Opening Box | `OpeningBoxStrategy` | `OpeningBoxConfig` | `5m` | Opening-range rejection and breakout-pullback strategy. |
| `double_bollinger` | Double Bollinger | `DoubleBollingerStrategy` | `DoubleBollingerConfig` | `1d` | Dual-band reversal/breakout strategy. |
| `bollinger_directed` | Bollinger Directed | `BollingerDirectedStrategy` | `BollingerDirectedConfig` | `1d` | Pine-style Bollinger crossover/crossunder stop-entry strategy with direction control. |
| `quick_flip_scalper` | Quick Flip Scalper | `QuickFlipScalperStrategy` | `QuickFlipScalperConfig` | `5m` | Opening-box manipulation and reversal strategy. |
| `fvg_scalping` | FVG Scalping | `FVGScalpingStrategy` | `FVGScalpingConfig` | `1m` | Intraday fair-value-gap retest with engulfing confirmation. |
| `fvg_day_trade` | FVG Day Trade | `FVGDayTradeStrategy` | `FVGDayTradeConfig` | `5m` | Session fair-value-gap day strategy on 5m bars. |
| `quantified_fvg_engulfing` | Quantified FVG Engulfing | `QuantifiedFVGEngulfingStrategy` | `QuantifiedFVGEngulfingConfig` | `15m` | Threshold strategy using ATR-normalized bullish/bearish FVG and engulfing values (`core.patterns.fvg_engulfing.quantify_fvg_and_engulfing`) for directional entries. |
| `fvg_opening_box_confluence` | FVG Opening Box Confluence | `FVGOpeningBoxConfluenceStrategy` | `FVGOpeningBoxConfluenceConfig` | `5m` | Opening-box anchored strategy using FVG overlap/consecutive and engulfing confluence. |
| `price_action_reversal_breakout` | Price Action Reversal Breakout | `PriceActionReversalBreakoutStrategy` | `PriceActionReversalBreakoutConfig` | `15m` | EMA-anchored price-action strategy with trend continuation breakouts, range fakeout fades, and post-trend-break reversal gating. |

Also present but **not registered** (no `StrategyDefinition`, so it doesn't
appear in `STRATEGY_REGISTRY`/the table above): `strategies/generic/trendlines/trendline_chart.py`
— an exploratory trendline-construction module, orphaned in the original
`finance/trading_strategies` repo before this consolidation.

### Quick registry usage

```python
from market_lab.strategies import list_strategies, build_strategy

for d in list_strategies():
    print(d.name, d.default_interval)

s = build_strategy("bollinger_directed", length=20, mult=2.0, direction=0)
print(type(s).__name__)
```

## `vp_playbook` setups (`market_lab.strategies.vp_playbook.setups`, 5)

The first four mechanize Trader Dale's *Volume Profile* book; the fifth ports a
TradingView indicator. Each is a `detect(df, atr, **kwargs) -> list[TradeLevel]`
function (not a `Strategy` subclass), backtested with
`strategies.vp_playbook.backtest.engine.simulate_trades` + `report.summarize`
(bar-by-bar simulation, R-multiple accounting).

| Registry Key | Name | Detector | Summary |
|---|---|---|---|
| `volume_accumulation` | Volume Accumulation | `setups.volume_accumulation.detect` | Rotation-then-breakout, priced at the rotation's Volume Profile POC. |
| `trend` | Trend | `setups.trend.detect` | Same rotation-then-breakout shape as Volume Accumulation, but only when it continues an existing trend. |
| `rejection` | Rejection | `setups.rejection.detect` | Strong swing rejection, priced at the rejection window's Volume Profile POC. |
| `fair_value_gap` | Fair Value Gap | `setups.fair_value_gap.detect` | 3-candle imbalance (`core.pd_array.find_fair_value_gaps`) traded from its starting edge; meant to be combined with the other three via `add_confluences`. |
| `volume_weighted_order_block` | Volume-Weighted Order Block | `setups.volume_weighted_order_block.detect` | Raw-pivot order block (`core.pd_array.find_volume_weighted_order_blocks`) confirmed by an ATR-displacement trigger, filtered by volume strength; ported from the TradingView indicator "Volume-Weighted Order Block Zones" [BigBeluga]. Opt-in like Fair Value Gap — not in `scanning.scanner.DEFAULT_SETUPS`. |

Two more pieces in this family aren't standalone registry entries, by
design (they compose over the four above rather than detecting their own
levels):
- `setups/reversal.py::apply_reversals` — the Reversal-on-fail wrapper,
  applicable to any of the four setups' levels.
- `setups/price_action.py` — six Price Action confirmation strategies
  (Support↔Resistance flip, Open-Drive, Daily/Weekly High-Low flip, Session
  Open, Daily Open, AB=CD) plus `add_confluences`, used to *tag* the four
  core setups' levels rather than generate their own.

### Quick registry usage

```python
from market_lab.core.indicators import atr as compute_atr
from market_lab.strategies.registry import SETUP_REGISTRY

levels = SETUP_REGISTRY["fair_value_gap"].detect_fn(df, compute_atr(df))
```

## Both families together

```python
from market_lab.strategies.registry import list_all_trading_logic

for entry in list_all_trading_logic():
    print(entry["family"], entry["key"], entry["name"])
```

## Maintenance notes

- Adding a **generic** strategy: update `strategies/generic/<domain>/...`,
  `strategies/generic/__init__.py`, `strategies/registry.py`
  (`STRATEGY_REGISTRY`), `strategies/__init__.py`, and this file — then run
  `python scripts/validate_strategy_catalog.py` to confirm the catalog and
  registry agree.
- Adding a **vp_playbook** setup: update `strategies/vp_playbook/setups/...`,
  `strategies/registry.py` (`SETUP_REGISTRY`), and this file. Not currently
  covered by `validate_strategy_catalog.py` (see below) — check by eye.

`scripts/validate_strategy_catalog.py` checks that every `STRATEGY_REGISTRY`
key (generic family only) appears in this file's first table, and vice
versa. It does not yet check `SETUP_REGISTRY` against the second table —
extending it to do so is a reasonable small follow-up, not done here since
this file's job was accuracy today, not the checker's scope.

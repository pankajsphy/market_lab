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

## Setups (`SETUP_REGISTRY`, 27)

Each is a `detect(df, atr, **kwargs) -> list[TradeLevel]` function (not a
`Strategy` subclass), backtested with
`strategies.vp_playbook.backtest.engine.simulate_trades` +
`report.summarize` (bar-by-bar simulation, R-multiple accounting) and
measured through `market_lab.probabilities.measure.measure_setup`.

### `vp_playbook` -- the book setups (`strategies/vp_playbook/setups/`, 7)

The first four mechanize Trader Dale's *Volume Profile* book; the fifth ports
a TradingView indicator; the sixth is a Price Action confirmation strategy
that detects its own levels and so is a setup in its own right.

| Registry Key | Name | Detector | Horizons | Summary |
|---|---|---|---|---|
| `volume_accumulation` | Volume Accumulation | `setups.volume_accumulation.detect` | intraday, swing, position | Rotation-then-breakout, priced at the rotation's Volume Profile POC. |
| `trend` | Trend | `setups.trend.detect` | intraday, swing, position | Same rotation-then-breakout shape as Volume Accumulation, but only when it continues an existing trend. |
| `rejection` | Rejection | `setups.rejection.detect` | intraday, swing, position | Strong swing rejection, priced at the rejection window's Volume Profile POC. |
| `fair_value_gap` | Fair Value Gap | `setups.fair_value_gap.detect` | intraday, swing, position | 3-candle imbalance (`core.pd_array.find_fair_value_gaps`) traded from its starting edge; meant to be combined with the other three via `add_confluences`. |
| `volume_weighted_order_block` | Volume-Weighted Order Block | `setups.volume_weighted_order_block.detect` | intraday, swing, position | Raw-pivot order block confirmed by an ATR-displacement trigger, filtered by volume strength; ported from "Volume-Weighted Order Block Zones" [BigBeluga]. Not in `scanning.scanner.DEFAULT_SETUPS`. |
| `sr_flip` | S/R Flip | `setups.price_action.sr_flip` | intraday, swing | Role reversal off a single strong swing (`scanning.structure_ext.classify_swing_strength`), with no clustering, multi-touch gate or ranking. Registered as the deliberate baseline for `sr_map_flip_retest` -- if the ranked version can't beat it, the extra machinery isn't earning its keep. |
| `open_drive` | Open Drive | `setups.price_action.open_drive` | scalp, intraday | A one-sided push straight from the session open, traded back to the session's opening price. Registered as-is from `price_action.py`, where it was already a full detector rather than a confluence tag. |

Two pieces in this family aren't registry entries, by design (they compose
over the others rather than detecting their own levels):
- `setups/reversal.py::apply_reversals` -- the Reversal-on-fail wrapper.
- `setups/price_action.py`'s other five confirmation strategies (S/R flip,
  Daily/Weekly High-Low flip, Session Open, Daily Open, AB=CD) plus
  `add_confluences`, used to *tag* other setups' levels.

### `library/swing` -- structure and profile setups (`strategies/setups/swing/`, 14)

Built entirely from existing `core/` primitives; no new indicator maths.
Most natural on daily bars, but measurable intraday too -- which of those is
the real edge is a question the probability table answers rather than assumes.

| Registry Key | Name | Detector | Horizons | Summary |
|---|---|---|---|---|
| `nwo_reversal` | Neural Weight Oscillator Reversal | `setups.swing.nwo_reversal.detect` | intraday, swing | The signal dots from Zeiierman's Neural Weight Oscillator, a Pine port (`core.neural_weight_oscillator`). A dot is three conditions ANDed -- crossover, extreme zone, and a "sweep" of the low ten bars back -- of which the author's published description mentions only the first. `require_zone`, `sweep_mode` and `use_training` are the ablation. |
| `order_block_retest` | Order Block Retest | `setups.swing.order_block_retest.detect` | intraday, swing, position | The last opposite-coloured candle before a BOS/ChoCH (`core.pd_array.find_order_blocks`), traded on the return to its near edge. Dated at the break, not at the block candle. |
| `breaker_block_retest` | Breaker Block Retest | `setups.swing.breaker_block_retest.detect` | intraday, swing, position | An order block price closed through (`core.pd_array.find_breaker_blocks`), flipped in polarity and traded from its near edge. |
| `unicorn` | Unicorn | `setups.swing.unicorn.detect` | intraday, swing, position | Same-bias Breaker Block and Fair Value Gap whose ranges overlap, priced at the overlap's near edge and dated at whichever half formed last. |
| `channel_break` | Channel / Wedge Break | `setups.swing.channel_break.detect` | swing | The break of a channel or wedge (`core.channels`) -- lesson 18's "trade the break, not the pattern". The wedge direction claim holds (65.9% / 74.1%) but plain channels do it harder (69.5% / 83.8%) and symmetrical triangles not at all, so slope predicts rather than convergence. |
| `liquidity_sweep_reversal` | Liquidity Sweep Reversal | `setups.swing.liquidity_sweep_reversal.detect` | intraday, swing, position | A resting pool (`core.liquidity.find_liquidity_levels`) wicked through and rejected, traded back against the sweep. Only `swept_kind="wick"` qualifies. |
| `smc_order_block` | SMC Order Block | `setups.swing.smc_order_block.detect` | intraday, swing, position | LuxAlgo-style order block (`core.smc_luxalgo.find_order_blocks`) -- the impulse leg's most extreme parsed candle. An independent second opinion on `order_block_retest`. |
| `value_area_edge_fade` | Value Area Edge Fade | `setups.swing.value_area_edge_fade.detect` | intraday, swing, position | VAH/VAL faded back toward the POC, gated to balanced (D-shaped) rolling profiles via `scanning.profile_shapes`. |
| `rsi_divergence_reversal` | RSI Divergence Reversal | `setups.swing.rsi_divergence_reversal.detect` | intraday, swing | Regular RSI divergence (`core.divergence`) -- price makes the extreme swing, RSI refuses. Regular only: hidden argues continuation, the opposite trade. RSI alone of the six oscillators supported, so one idea gets one column. Dated at the bar it became knowable, `swing_lookback` bars after the pivot. |
| `sfp_liquidity_combo` | SFP at Liquidity | `setups.swing.sfp_liquidity_combo.detect` | intraday, swing | A Swing Failure Pattern at an unswept liquidity pool (`core.sfp_liquidity`), confirmed by the next bar and agreeing with the trend one timeframe up -- BigBeluga Market Concepts lesson 13. Those two gates *are* the setup: the bare combo is ~90% the same trades as `liquidity_sweep_reversal`, which is its deliberate baseline. Higher timeframe comes from resampling the frame itself, since a detector cannot fetch. |
| `wave_entry` | Wave Entry | `setups.swing.wave_entry.detect` | intraday, swing | The wave-2, wave-4 and correction-C entry zones of BigBeluga Wave Analysis lesson 13 (`core.wave_entries`), each carrying the Elliott rule that invalidates it. Zones are projected forward from a confirmed prior wave, never read off a finished count. `style` measures the lesson's own open question: aggressive (the zone as a resting order) wins 49.6% over 7,821 trades; confirmed (waiting for a lower-degree change of character) wins 63.0% over 308. No wave-5 entry -- the lesson refuses late fifth waves. |
| `stacked_level_reaction` | Stacked Level Reaction | `setups.swing.stacked_level_reaction.detect` | intraday, swing | A reaction where three independent *families* of level agree on one price (`core.key_levels`) -- BigBeluga Market Concepts lesson 16. Families, not levels: three FVGs at one price is one observation. Three is the measured floor; two-family clusters cover 44% of a chart's price range against 19% for three. Its baseline is `sr_map_reaction`, the same reaction at a single qualified zone. |
| `sr_map_reaction` | S/R Map Reaction | `setups.swing.sr_map_reaction.detect` | intraday, swing | Decisive rejection at a multi-timeframe S/R zone (`core.sr_map.build_sr_map`) that had already been tested twice -- BigBeluga Market Concepts lesson 14's "trade the reactions, not the touches". Higher timeframes come from resampling the frame itself, since a detector cannot fetch. |
| `sr_map_flip_retest` | S/R Map Flip Retest | `setups.swing.sr_map_flip_retest.detect` | intraday, swing | A tested zone that broke and is being retested from its new side -- the same lesson's role reversal, on ranked multi-touch zones rather than `sr_flip`'s single swings. |

### `library/intraday` -- session-anchored setups (`strategies/setups/intraday/`, 6)

These key off where price sits *within its session*, which is a property
daily bars do not have -- they return `[]` on daily-or-coarser frames. Not
the swing setups on faster bars.

| Registry Key | Name | Detector | Horizons | Summary |
|---|---|---|---|---|
| `opening_range_break_retest` | Opening Range Break Retest | `setups.intraday.opening_range_break_retest.detect` | scalp, intraday | The session's opening range breaks; the broken edge is traded on the retest. At most one per session. |
| `vwap_band_fade` | VWAP Band Fade | `setups.intraday.vwap_band_fade.detect` | scalp, intraday | A close outside the session VWAP's standard-deviation band (`indicators.vwap_bands`, `reset_period="D"`), faded back toward VWAP. `trigger="failed_probe"` reads the band as a rejection instead (poke out, close back inside); measured as no better, default stays off. |
| `session_vwap_reclaim` | Session VWAP Reclaim | `setups.intraday.session_vwap_reclaim.detect` | scalp, intraday | Price closes back across session VWAP after holding the other side, traded on the retest of the line. |
| `prior_day_level_reaction` | Prior Day Level Reaction | `setups.intraday.prior_day_level_reaction.detect` | scalp, intraday | Yesterday's high as resistance and low as support, live from each session's open. |
| `intraday_fvg_retest` | Intraday FVG Retest | `setups.intraday.intraday_fvg_retest.detect` | scalp, intraday | Fair Value Gaps whose three candles fall inside one session -- excludes the overnight gap, which is a different phenomenon (NDOG). |
| `initial_balance_failure` | Initial Balance Failure | `setups.intraday.initial_balance_failure.detect` | scalp, intraday | Price probes outside the first hour's range and closes back inside; the failed edge is faded. Named for the failure because the successful extension is `opening_range_break_retest` with a longer window. |

### Context filters (`strategies/setups/filters.py`)

Not setups -- they take a detector's levels and return the subset that
passes, tagging survivors in `level.confluences`. The sweep measures each
setup raw *and* through each filter, so "this filter raises the hit rate" is
a number rather than a claim. All are causal: a level on bar `t` is judged
only on what was knowable at `t`.

| Filter | Keeps |
|---|---|
| `pd_zone` | longs in the discount half of the dealing range, shorts in the premium half |
| `trend_matrix` | levels agreeing with `core.trend_matrix` at that bar |
| `htf_bias` | levels agreeing with the structural bias one timeframe up (needs a second frame) |
| `volume_node` | levels priced within a tolerance of the trailing profile's POC |
| `session_time` | intraday levels away from the session's open and close |

### Quick usage

```python
from market_lab.core.indicators import atr as compute_atr
from market_lab.horizons import resolve
from market_lab.probabilities.measure import measure_setup
from market_lab.strategies.registry import SETUP_REGISTRY

horizon = resolve("intraday", "US")
measurement, trades, levels = measure_setup(
    df, compute_atr(df), "unicorn", SETUP_REGISTRY["unicorn"].detect_fn, horizon
)
print(measurement.win_rate, measurement.win_rate_lb, measurement.entered)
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
  (`STRATEGY_REGISTRY`), `strategies/__init__.py`, and this file.
- Adding a **setup**: update `strategies/setups/<horizon>/...` (or
  `strategies/vp_playbook/setups/...` for a book setup), its package
  `__init__.py`, `strategies/registry.py` (`SETUP_REGISTRY`, including
  `horizons=`), and this file.
- Either way, run `python scripts/validate_strategy_catalog.py`, which now
  checks both registries against this file and rejects unknown horizons.

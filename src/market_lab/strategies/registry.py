"""Central strategy registry for discovery, wiring, and UI integration.

Also the single discovery surface across this repo's two trading-logic
families -- see `list_all_trading_logic()`. The two families are
deliberately kept on separate execution engines rather than force-unified:
`STRATEGY_REGISTRY` entries are `Strategy` subclasses run through
`core.backtest.BacktestEngine` (per-day/per-bar signal generation, generic
across many strategies, with a `grid_search()` parameter sweep);
`SETUP_REGISTRY` entries are `vp_playbook`-family `detect(df, atr) ->
list[TradeLevel]` functions run through `strategies.vp_playbook.backtest.
engine.simulate_trades` (book-specific setups with R-multiple accounting
and confluence tagging). Different data contracts, different questions --
unifying them is a real design project, not a rename, and is intentionally
out of scope here. This module just makes both listable from one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Type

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
from market_lab.strategies.setups.intraday import (
    initial_balance_failure,
    intraday_fvg_retest,
    opening_range_break_retest,
    prior_day_level_reaction,
    session_vwap_reclaim,
    vwap_band_fade,
)
from market_lab.strategies.setups.swing import (
    breaker_block_retest,
    channel_break,
    liquidity_sweep_reversal,
    nwo_reversal,
    order_block_retest,
    rsi_divergence_reversal,
    sfp_liquidity_combo,
    smc_inducement_entry,
    smc_order_block,
    sr_map_flip_retest,
    sr_map_reaction,
    stacked_level_reaction,
    unicorn,
    value_area_edge_fade,
    wave_entry,
)
from market_lab.strategies.vp_playbook.setups import (
    fair_value_gap,
    price_action,
    rejection,
    trend,
    volume_accumulation,
    volume_weighted_order_block,
)


@dataclass(frozen=True)
class StrategyDefinition:
    name: str
    strategy_class: Type[Strategy]
    config_class: type
    default_interval: str
    notes: str
    family: str = "generic"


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


@dataclass(frozen=True)
class SetupDefinition:
    """A `vp_playbook`-family setup detector. NOT interchangeable with
    `StrategyDefinition` -- `detect_fn` is a plain `detect(df, atr, **kwargs)
    -> list[TradeLevel]` function, not a `Strategy` subclass, and runs
    through `strategies.vp_playbook.backtest.engine.simulate_trades` rather
    than `core.backtest.BacktestEngine`. Listed here purely for discovery.
    """

    name: str
    detect_fn: Callable[..., list]
    family: str
    notes: str
    # Which `market_lab.horizons` keys this setup is meant to be measured on.
    # Session-anchored setups return [] on daily bars, and a daily-structure
    # setup measured on 5-minute bars answers a question nobody asked -- so
    # the sweep reads this rather than running every setup on every horizon.
    horizons: tuple[str, ...] = ("swing",)


# Mirrors `scanning.scanner.DEFAULT_SETUPS` (volume_accumulation/trend/
# rejection) plus fair_value_gap -- vp_playbook's remaining Price Action
# confirmation strategies (ab_cd, session_open, daily_open, ...) and the
# Reversal-on-fail wrapper are compositional helpers over these, not
# standalone setups, so they're not listed as their own registry entries
# (same line `scanner.py` itself already draws). `open_drive` and `sr_flip`
# are the exceptions: both detect their own levels, so both are registered
# as-is.
SETUP_REGISTRY: dict[str, SetupDefinition] = {
    "volume_accumulation": SetupDefinition(
        name="Volume Accumulation",
        detect_fn=volume_accumulation.detect,
        family="vp_playbook",
        notes="Rotation-then-breakout, priced at the rotation's Volume Profile POC.",
        horizons=("intraday", "swing", "position"),
    ),
    "trend": SetupDefinition(
        name="Trend",
        detect_fn=trend.detect,
        family="vp_playbook",
        notes="Same rotation-then-breakout shape as Volume Accumulation, but only when it continues an existing trend.",
        horizons=("intraday", "swing", "position"),
    ),
    "rejection": SetupDefinition(
        name="Rejection",
        detect_fn=rejection.detect,
        family="vp_playbook",
        notes="Strong swing rejection, priced at the rejection window's Volume Profile POC.",
        horizons=("intraday", "swing", "position"),
    ),
    "fair_value_gap": SetupDefinition(
        name="Fair Value Gap",
        detect_fn=fair_value_gap.detect,
        family="vp_playbook",
        notes="3-candle imbalance traded from its starting edge; meant to be combined with the other setups via add_confluences.",
        horizons=("intraday", "swing", "position"),
    ),
    "volume_weighted_order_block": SetupDefinition(
        name="Volume-Weighted Order Block",
        detect_fn=volume_weighted_order_block.detect,
        family="vp_playbook",
        notes=(
            "Raw-pivot order block confirmed by an ATR-displacement trigger and filtered by volume "
            "strength; ported from the TradingView indicator 'Volume-Weighted Order Block Zones' "
            "[BigBeluga]. Opt-in like fair_value_gap -- not in scanning.scanner.DEFAULT_SETUPS."
        ),
        horizons=("intraday", "swing", "position"),
    ),
    # --- library/swing: structure and profile setups, most natural on daily
    # bars but measurable intraday too (see SetupDefinition.horizons).
    "order_block_retest": SetupDefinition(
        name="Order Block Retest",
        detect_fn=order_block_retest.detect,
        family="library",
        notes="Last opposite-coloured candle before a BOS/ChoCH, traded on the return to its near edge.",
        horizons=("intraday", "swing", "position"),
    ),
    "breaker_block_retest": SetupDefinition(
        name="Breaker Block Retest",
        detect_fn=breaker_block_retest.detect,
        family="library",
        notes="An order block price closed through, flipped in polarity and traded from its near edge.",
        horizons=("intraday", "swing", "position"),
    ),
    "unicorn": SetupDefinition(
        name="Unicorn",
        detect_fn=unicorn.detect,
        family="library",
        notes="Same-bias Breaker Block and Fair Value Gap whose ranges overlap; priced at the overlap's near edge.",
        horizons=("intraday", "swing", "position"),
    ),
    "liquidity_sweep_reversal": SetupDefinition(
        name="Liquidity Sweep Reversal",
        detect_fn=liquidity_sweep_reversal.detect,
        family="library",
        notes="A resting liquidity pool wicked through and rejected, traded back against the sweep.",
        horizons=("intraday", "swing", "position"),
    ),
    "rsi_divergence_reversal": SetupDefinition(
        name="RSI Divergence Reversal",
        detect_fn=rsi_divergence_reversal.detect,
        family="library",
        notes=(
            "Regular RSI divergence -- price makes the extreme swing, RSI refuses to confirm it. "
            "Regular only; hidden divergence argues continuation, which is the opposite trade. "
            "RSI alone of the six oscillators core.divergence supports, because six keys for one "
            "idea would put six thin columns in the table. Dated at the bar the divergence became "
            "knowable, which is swing_lookback bars after the pivot -- find_swings centres its "
            "window, so nobody could have seen it earlier."
        ),
        horizons=("intraday", "swing"),
    ),
    "sfp_liquidity_combo": SetupDefinition(
        name="SFP at Liquidity",
        detect_fn=sfp_liquidity_combo.detect,
        family="library",
        notes=(
            "A Swing Failure Pattern at an unswept liquidity pool, confirmed by the next bar and "
            "aligned with the trend one timeframe up -- BigBeluga Market Concepts lesson 13. "
            "liquidity_sweep_reversal is the deliberate baseline: the bare combo is ~90% the same "
            "trades, so the confirmation and trend rules are what this has to be earning its keep on. "
            "Measured, it does not -- the baseline wins on both horizons (see "
            "docs/market_concepts_gap_analysis.md); registered so the claim stays measurable."
        ),
        horizons=("intraday", "swing"),
    ),
    "smc_inducement_entry": SetupDefinition(
        name="SMC Inducement Entry",
        detect_fn=smc_inducement_entry.detect,
        family="library",
        notes=(
            "BigBeluga SMC Course lessons 02-05: in a confirmed 20-bar swing trend, wait for the first "
            "pullback low after the BOS (the inducement) to be traded through, a reaction that holds "
            "beyond the protected level, then an internal (3-bar) break back with the trend. "
            "smc_first_pullback_entry is the deliberate baseline (the course's 'Entry A'). "
            "Measured on 63 watchlist tickers (5y daily): 64% wins with the course's stop and weak-high "
            "target, but at a median planned R:R of 0.7 that is +0.06R; at 1 ATR:1 ATR it is 49% vs the "
            "baseline's 52%. Waiting improves the hit rate, not the expectancy (docs/smc_course_gap_analysis.md)."
        ),
        horizons=("swing", "position"),
    ),
    "smc_first_pullback_entry": SetupDefinition(
        name="SMC First Pullback Entry",
        detect_fn=smc_inducement_entry.detect_first_pullback,
        family="library",
        notes=(
            "The baseline for smc_inducement_entry: a limit at the first pullback low after the swing BOS "
            "-- what SMC Course lesson 05 says gets stopped out. With the course's stop 0.1 ATR under the low, 95% "
            "are (381 trades, 5y daily); the rest are rare 20R+ outliers. Registered so the claim stays measurable."
        ),
        horizons=("swing", "position"),
    ),
    "smc_order_block": SetupDefinition(
        name="SMC Order Block",
        detect_fn=smc_order_block.detect,
        family="library",
        notes=(
            "LuxAlgo-style order block (the impulse leg's most extreme parsed candle) -- an independent "
            "second opinion on order_block_retest, which anchors to the last opposite candle instead."
        ),
        horizons=("intraday", "swing", "position"),
    ),
    "value_area_edge_fade": SetupDefinition(
        name="Value Area Edge Fade",
        detect_fn=value_area_edge_fade.detect,
        family="library",
        notes="VAH/VAL faded back toward the POC, gated to balanced (D-shaped) rolling profiles.",
        horizons=("intraday", "swing", "position"),
    ),
    # --- library/intraday: session-anchored. These return [] on daily bars.
    "opening_range_break_retest": SetupDefinition(
        name="Opening Range Break Retest",
        detect_fn=opening_range_break_retest.detect,
        family="library",
        notes="The session's opening range breaks, and the broken edge is traded on the retest.",
        horizons=("scalp", "intraday"),
    ),
    "vwap_band_fade": SetupDefinition(
        name="VWAP Band Fade",
        detect_fn=vwap_band_fade.detect,
        family="library",
        notes="A close outside the session VWAP's standard-deviation band, faded back toward VWAP. "
              "`trigger='failed_probe'` reads the same band as a rejection instead "
              "(BigBeluga's Session VWAP Profile); measured as no better -- see "
              "docs/vwap_band_profile.md -- so the default stays the close-outside rule "
              "that every stored row was measured under.",
        horizons=("scalp", "intraday"),
    ),
    "session_vwap_reclaim": SetupDefinition(
        name="Session VWAP Reclaim",
        detect_fn=session_vwap_reclaim.detect,
        family="library",
        notes="Price closes back across session VWAP after holding the other side, traded on the retest of VWAP.",
        horizons=("scalp", "intraday"),
    ),
    "prior_day_level_reaction": SetupDefinition(
        name="Prior Day Level Reaction",
        detect_fn=prior_day_level_reaction.detect,
        family="library",
        notes="Yesterday's high as resistance and low as support, live from each session's open.",
        horizons=("scalp", "intraday"),
    ),
    "intraday_fvg_retest": SetupDefinition(
        name="Intraday FVG Retest",
        detect_fn=intraday_fvg_retest.detect,
        family="library",
        notes="Fair Value Gaps whose three candles fall inside one session, excluding the overnight gap.",
        horizons=("scalp", "intraday"),
    ),
    "initial_balance_failure": SetupDefinition(
        name="Initial Balance Failure",
        detect_fn=initial_balance_failure.detect,
        family="library",
        notes="Price probes outside the first hour's range and closes back inside; the failed edge is faded.",
        horizons=("scalp", "intraday"),
    ),
    "sr_map_reaction": SetupDefinition(
        name="S/R Map Reaction",
        detect_fn=sr_map_reaction.detect,
        family="library",
        notes="Decisive rejection at a multi-timeframe S/R zone that had already been tested twice (BigBeluga lesson 14).",
        horizons=("intraday", "swing"),
    ),
    "stacked_level_reaction": SetupDefinition(
        name="Stacked Level Reaction",
        detect_fn=stacked_level_reaction.detect,
        family="library",
        notes=(
            "A reaction where three independent families of level agree on one price "
            "-- BigBeluga Market Concepts lesson 16's central claim. The baseline it "
            "must beat is sr_map_reaction, the same reaction at a single qualified "
            "zone; min_independence=1 measures that baseline through this same "
            "detector. Measured that way, confluence is real here and the step is "
            "sharp: 1 and 2 families win 45-51% with negative expectancy on both "
            "horizons, 3 steps to 58.3% (216 swing trades, +0.18R) and 59.1% (193 "
            "intraday, +0.10R). Two families were rejected on geometry too -- they "
            "cover 44% of a chart's price range against 19% for three. Note the "
            "baseline still wins intraday (68% on 139 trades), so this is the best "
            "reading of lesson 16, not the best intraday setup in the repo."
        ),
        horizons=("intraday", "swing"),
    ),
    "wave_entry": SetupDefinition(
        name="Wave Entry",
        detect_fn=wave_entry.detect,
        family="library",
        notes=(
            "The wave-2, wave-4 and correction-C entry zones of BigBeluga Wave "
            "Analysis lesson 13, each with the Elliott rule that invalidates it. "
            "Zones are projected forward from a confirmed prior wave, never read "
            "off a finished count -- a completed count knows how wave 5 ended. "
            "`style` measures the lesson's own open question: aggressive takes the "
            "zone as a resting order, confirmed waits for the lower-degree change "
            "of character. No wave-5 entry: the lesson refuses late fifth waves."
        ),
        horizons=("intraday", "swing"),
    ),
    "nwo_reversal": SetupDefinition(
        name="Neural Weight Oscillator Reversal",
        detect_fn=nwo_reversal.detect,
        family="library",
        notes=(
            "The signal dots from Zeiierman's Neural Weight Oscillator (core."
            "neural_weight_oscillator), a Pine port. The dot is three conditions "
            "ANDed -- crossover, an extreme zone, and a sweep of the low ten bars "
            "back -- and the author's published description mentions only the "
            "first. require_zone, sweep_mode and use_training exist so the sweep "
            "can attribute any edge to a condition rather than to the indicator. "
            "Note the oscillator is two-thirds trend at the shipped weights, so "
            "bull and bear dot counts are asymmetric by construction."
        ),
        horizons=("intraday", "swing"),
    ),
    "channel_break": SetupDefinition(
        name="Channel / Wedge Break",
        detect_fn=channel_break.detect,
        family="library",
        notes=(
            "The break of a channel or wedge (core.channels) -- BigBeluga Market "
            "Concepts lesson 18's 'trade the break, not the pattern'. The lesson's "
            "wedge claim holds walk-forward (rising wedges broke down 65.9% of 179, "
            "falling broke up 74.1% of 112) but is misattributed: plain ascending "
            "and descending channels do it harder (69.5% and 83.8%), and a "
            "symmetrical triangle -- converging without slope -- is 53%. The slope "
            "predicts, not the convergence. `kinds` is how that gets re-measured."
        ),
        horizons=("swing",),
    ),
    "sr_map_flip_retest": SetupDefinition(
        name="S/R Map Flip Retest",
        detect_fn=sr_map_flip_retest.detect,
        family="library",
        notes="A tested zone that broke and is now being retested from its new side -- the lesson's role reversal.",
        horizons=("intraday", "swing"),
    ),
    "sr_flip": SetupDefinition(
        name="S/R Flip",
        detect_fn=price_action.sr_flip,
        family="vp_playbook",
        notes=(
            "Role reversal off a single strong swing, with no clustering, multi-touch gate or ranking. "
            "Registered as the deliberate baseline for sr_map_flip_retest: if the ranked multi-touch "
            "version cannot beat this, the extra machinery is not earning its keep."
        ),
        horizons=("intraday", "swing"),
    ),
    "open_drive": SetupDefinition(
        name="Open Drive",
        detect_fn=price_action.open_drive,
        family="vp_playbook",
        notes=(
            "A one-sided push straight from the session open, traded back to the session's opening price. "
            "Already implemented as a vp_playbook Price Action confirmation strategy and registered here "
            "as-is -- it detects its own levels, so it is a setup in its own right on intraday data."
        ),
        horizons=("scalp", "intraday"),
    ),
}


def list_setups() -> list[SetupDefinition]:
    return list(SETUP_REGISTRY.values())


def list_all_trading_logic() -> list[dict]:
    """One discovery surface across both families -- what the consolidation
    plan calls the "shared registry": every `Strategy` and every `vp_playbook`
    setup, listable together, without pretending they're built/run the same
    way (see `build_strategy` for the `generic` family; call a setup's own
    `detect_fn(df, atr, **kwargs)` directly for the `vp_playbook` family).
    """
    entries = [
        {"key": key, "family": d.family, "name": d.name, "notes": d.notes} for key, d in STRATEGY_REGISTRY.items()
    ]
    entries += [
        {"key": key, "family": d.family, "name": d.name, "notes": d.notes} for key, d in SETUP_REGISTRY.items()
    ]
    return entries


def build_strategy(key: str, **config_overrides: Any) -> Strategy:
    definition = get_strategy_definition(key)
    cfg = definition.config_class(**config_overrides)
    return definition.strategy_class(cfg)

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
from market_lab.strategies.vp_playbook.setups import (
    fair_value_gap,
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


# Mirrors `scanning.scanner.DEFAULT_SETUPS` (volume_accumulation/trend/
# rejection) plus fair_value_gap -- vp_playbook's Price Action confirmation
# strategies (sr_flip, open_drive, ab_cd, ...) and the Reversal-on-fail
# wrapper are compositional helpers over these, not standalone setups, so
# they're not listed as their own registry entries either (same line
# `scanner.py` itself already draws).
SETUP_REGISTRY: dict[str, SetupDefinition] = {
    "volume_accumulation": SetupDefinition(
        name="Volume Accumulation",
        detect_fn=volume_accumulation.detect,
        family="vp_playbook",
        notes="Rotation-then-breakout, priced at the rotation's Volume Profile POC.",
    ),
    "trend": SetupDefinition(
        name="Trend",
        detect_fn=trend.detect,
        family="vp_playbook",
        notes="Same rotation-then-breakout shape as Volume Accumulation, but only when it continues an existing trend.",
    ),
    "rejection": SetupDefinition(
        name="Rejection",
        detect_fn=rejection.detect,
        family="vp_playbook",
        notes="Strong swing rejection, priced at the rejection window's Volume Profile POC.",
    ),
    "fair_value_gap": SetupDefinition(
        name="Fair Value Gap",
        detect_fn=fair_value_gap.detect,
        family="vp_playbook",
        notes="3-candle imbalance traded from its starting edge; meant to be combined with the other setups via add_confluences.",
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

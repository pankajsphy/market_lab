"""Setup detectors beyond the `vp_playbook` book setups, split by the horizon
they are meant to be measured on.

Same contract as that family -- `detect(df, atr, **kwargs) -> list[TradeLevel]`
-- so they run through the same `vp_playbook.backtest.engine.simulate_trades`
and land in the same probability table. What differs is the question each
group answers:

- `swing/`    multi-day holds on daily bars, built from structure and PD-array
              primitives that need swing history to mean anything.
- `intraday/` session-anchored setups (opening range, session VWAP, prior-day
              levels) measured with `flat_at_session_close=True`. These are not
              the swing setups on faster bars -- they key off where price is
              *within its session*, which is a property daily bars don't have.

Every detector here is assembled from existing `core/` primitives; none of
them implements new indicator maths.
"""

from __future__ import annotations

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
    smc_order_block,
    sr_map_flip_retest,
    sr_map_reaction,
    stacked_level_reaction,
    unicorn,
    value_area_edge_fade,
    wave_entry,
)

__all__ = [
    "breaker_block_retest",
    "initial_balance_failure",
    "intraday_fvg_retest",
    "channel_break",
    "liquidity_sweep_reversal",
    "opening_range_break_retest",
    "nwo_reversal",
    "order_block_retest",
    "rsi_divergence_reversal",
    "prior_day_level_reaction",
    "session_vwap_reclaim",
    "sfp_liquidity_combo",
    "smc_order_block",
    "sr_map_flip_retest",
    "sr_map_reaction",
    "stacked_level_reaction",
    "unicorn",
    "value_area_edge_fade",
    "wave_entry",
    "vwap_band_fade",
]

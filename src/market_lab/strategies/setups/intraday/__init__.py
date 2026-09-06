"""Session-anchored intraday setup detectors.

Each keys off where price sits *within its trading session* -- the opening
range, session VWAP, the prior day's high/low, the initial balance -- which is
a property daily bars do not have. All of them return [] on daily-or-coarser
frames, where `core.sessions.split_into_sessions` sees one bar per "session".

Measured with `simulate_trades(..., flat_at_session_close=True)`; see
`market_lab.horizons`.
"""

from __future__ import annotations

from . import (
    initial_balance_failure,
    intraday_fvg_retest,
    opening_range_break_retest,
    prior_day_level_reaction,
    session_vwap_reclaim,
    vwap_band_fade,
)

__all__ = [
    "initial_balance_failure",
    "intraday_fvg_retest",
    "opening_range_break_retest",
    "prior_day_level_reaction",
    "session_vwap_reclaim",
    "vwap_band_fade",
]

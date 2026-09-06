"""The `TradeLevel` contract: one candidate trade level, produced by a setup
detector and consumed by `strategies.vp_playbook.backtest.engine`.

Lives here rather than under `vp_playbook/` because it is the generic
contract shared by every setup family in this repo -- the `vp_playbook` book
setups, the swing setups, and the session-anchored intraday ones. It stays
importable from its original location (`vp_playbook.setups.base`) so nothing
that already depends on it had to change.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(kw_only=True)
class TradeLevel:
    """A single candidate trade level produced by a setup detector.

    `timestamp` is the bar at which the level became known (e.g. the
    breakout bar for a Volume Accumulation setup) -- a level is only
    tradeable strictly after this point, which the backtester enforces.
    `window_start`/`window_end` bound the sub-window of bars the level's
    Volume Profile (or swing) was computed over, kept mainly for charting
    and debugging.
    """

    timestamp: object
    price: float
    direction: str  # "long" | "short"
    setup_kind: str
    window_start: object | None = None
    window_end: object | None = None
    confluences: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.direction not in ("long", "short"):
            raise ValueError(f"direction must be 'long' or 'short', got {self.direction!r}")

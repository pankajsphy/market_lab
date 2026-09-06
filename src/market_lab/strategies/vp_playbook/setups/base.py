"""Shared `TradeLevel` type produced by every setup detector in this package.

The dataclass itself now lives in `market_lab.strategies.trade_level` -- it is
the contract every setup family in this repo shares, not just this one's. It
is re-exported here so this package's own detectors, and anything importing
from this long-standing location, keep working unchanged.
"""

from __future__ import annotations

from market_lab.strategies.trade_level import TradeLevel

__all__ = ["TradeLevel"]

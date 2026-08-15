"""Data-access helper kept alongside the `generic` strategy family exactly as
it worked in finance/trading_strategies -- a capitalized-column (Open/High/
Low/Close/Volume) yfinance fetcher every one of the 9 generic strategies was
written against.

Deliberately NOT unified with `market_lab.data.yfinance_source` (Phase 3's
lowercase-column version) yet: rewiring the 9 strategies to the new column
convention is real behavior-changing work, out of scope for this bulk move.
"""

from market_lab.strategies.generic_data_legacy.utils import fetch_ohlcv, summarise_trades

__all__ = ["fetch_ohlcv", "summarise_trades"]

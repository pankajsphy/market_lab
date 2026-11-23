"""A stock's sector, and the index or ETF its relative strength is measured against.

ASX stocks are compared with their S&P/ASX 200 GICS sector index (^AXHJ for
health care, ^AXMJ for materials, ...), US stocks with the matching Select
Sector SPDR ETF. Every one of the ASX indices was checked to return daily bars
from yfinance (2026-11); the ETFs come through OpenD like any US listing.

The sector comes from yfinance's profile, which names sectors Morningstar's
way ("Basic Materials", "Consumer Cyclical") rather than GICS's -- the table
below is that translation. A stock with no sector, or one the table does not
know, falls back to the broad market (S&P/ASX 200, or SPY), and the reading
says so rather than presenting the market as its sector.

Profiles change rarely and cost a slow HTTP call, so they are cached on disk
for 30 days.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_CACHE = Path(__file__).resolve().parents[3] / "scripts" / "outputs" / "sectors.json"
_TTL_SECONDS = 30 * 86400

# yfinance sector -> (S&P/ASX 200 sector index, US Select Sector SPDR)
_SECTORS = {
    "Basic Materials": ("^AXMJ", "XLB"),
    "Communication Services": ("^AXTJ", "XLC"),
    "Consumer Cyclical": ("^AXDJ", "XLY"),
    "Consumer Defensive": ("^AXSJ", "XLP"),
    "Energy": ("^AXEJ", "XLE"),
    "Financial Services": ("^AXFJ", "XLF"),
    "Healthcare": ("^AXHJ", "XLV"),
    "Industrials": ("^AXNJ", "XLI"),
    "Real Estate": ("^AXPJ", "XLRE"),
    "Technology": ("^AXIJ", "XLK"),
    "Utilities": ("^AXUJ", "XLU"),
}
_NAMES = {
    "^AXMJ": "S&P/ASX 200 Materials", "^AXTJ": "S&P/ASX 200 Communication Services",
    "^AXDJ": "S&P/ASX 200 Consumer Discretionary", "^AXSJ": "S&P/ASX 200 Consumer Staples",
    "^AXEJ": "S&P/ASX 200 Energy", "^AXFJ": "S&P/ASX 200 Financials", "^AXHJ": "S&P/ASX 200 Health Care",
    "^AXNJ": "S&P/ASX 200 Industrials", "^AXPJ": "S&P/ASX 200 A-REIT", "^AXIJ": "S&P/ASX 200 Information Technology",
    "^AXUJ": "S&P/ASX 200 Utilities", "^AXJO": "S&P/ASX 200",
    "XLB": "Materials Select Sector SPDR", "XLC": "Communication Services Select Sector SPDR",
    "XLY": "Consumer Discretionary Select Sector SPDR", "XLP": "Consumer Staples Select Sector SPDR",
    "XLE": "Energy Select Sector SPDR", "XLF": "Financial Select Sector SPDR", "XLV": "Health Care Select Sector SPDR",
    "XLI": "Industrial Select Sector SPDR", "XLRE": "Real Estate Select Sector SPDR",
    "XLK": "Technology Select Sector SPDR", "XLU": "Utilities Select Sector SPDR", "SPY": "SPDR S&P 500 ETF",
}


@dataclass(frozen=True)
class Benchmark:
    symbol: str          # what to fetch bars for
    name: str
    sector: str | None   # the stock's sector, as yfinance names it
    broad: bool          # True when this is the whole market, not the stock's sector


def _yahoo(symbol: str) -> str:
    s = symbol.upper()
    return s[3:] if s.startswith("US.") else s


def _load() -> dict:
    try:
        return json.loads(_CACHE.read_text())
    except (OSError, ValueError):
        return {}


def profile(symbol: str) -> dict:
    """{'sector', 'industry'} from yfinance, cached; empty values when unknown."""
    key = _yahoo(symbol)
    cache = _load()
    hit = cache.get(key)
    if hit and time.time() - hit.get("fetched", 0) < _TTL_SECONDS:
        return hit
    try:
        import yfinance as yf

        info = yf.Ticker(key).info or {}
        found = {"sector": info.get("sector"), "industry": info.get("industry"), "fetched": time.time()}
    except Exception:  # yfinance raises a variety of types per ticker
        logger.exception("sector lookup failed for %s", key)
        return hit or {"sector": None, "industry": None}
    cache[key] = found
    try:
        _CACHE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True))
    except OSError:
        logger.exception("could not write %s", _CACHE)
    return found


def benchmark_for(symbol: str, sector: str | None = None) -> Benchmark:
    """The sector index (ASX) or sector ETF (US) for `symbol`, else the broad market."""
    asx = symbol.upper().endswith(".AX")
    sector = sector if sector is not None else profile(symbol).get("sector")
    pair = _SECTORS.get(sector or "")
    if pair is None:
        broad = "^AXJO" if asx else "SPY"
        return Benchmark(broad, _NAMES[broad], sector, True)
    chosen = pair[0] if asx else pair[1]
    return Benchmark(chosen, _NAMES[chosen], sector, False)


def as_dict(benchmark: Benchmark) -> dict:
    return asdict(benchmark)

"""Which currency a position is denominated in, derived from its ticker.

The ledger held no currency at all, so an ASX position and a US one were
added together into a single "$" figure -- A$49,554 and US$88 reported as
$49,643, a number that is not money in any currency. Small while the US side
is small, wrong at any size.

Nothing here converts. Rates are a separate concern with their own staleness
and failure modes, and the portfolio deliberately shows each currency on its
own rather than a combined total resting on a fetched number. Sums are taken
*within* a currency; across currencies there is no sum.

The ticker is the whole signal: this ledger writes ASX names with yfinance's
`.AX` suffix and US names bare (`NFLX`, and OCC option symbols like
`NFLX261002P69000`, which are US-listed on a US underlying). A market that
is not in the suffix table is assumed to be US, which is right for every
ticker this ledger has held and wrong the day a third market is added --
so new markets go in `CURRENCY_BY_SUFFIX`, not into a special case somewhere
downstream.
"""

from __future__ import annotations

# Exchange suffix -> the currency its instruments trade and settle in.
CURRENCY_BY_SUFFIX = {
    ".AX": "AUD",   # ASX
}

DEFAULT_CURRENCY = "USD"

# Display order, so panels and totals do not reshuffle between reads.
CURRENCY_ORDER = ("AUD", "USD")


def currency_of(ticker: str) -> str:
    """The currency `ticker` is denominated in."""
    upper = (ticker or "").strip().upper()
    for suffix, code in CURRENCY_BY_SUFFIX.items():
        if upper.endswith(suffix):
            return code
    return DEFAULT_CURRENCY


def sort_key(code: str) -> tuple[int, str]:
    """Order currencies for display: the known ones first, then alphabetical."""
    return (CURRENCY_ORDER.index(code), "") if code in CURRENCY_ORDER else (len(CURRENCY_ORDER), code)

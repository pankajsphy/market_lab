"""The watchlist, for pickers that need a list of tickers to offer.

Read-only and file-backed: `config/watchlist.csv` is the source of truth and
nothing here writes to it. The list is small and changes when someone edits
the file, so it is re-read per request rather than cached -- an edit should
show up on the next page load, not after a restart.

No gateway call. A picker that fetched quotes to populate itself would turn
opening a page into dozens of requests, which is the mistake
`_option_holdings` already made once.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/watchlist")


@router.get("")
def watchlist() -> dict:
    """Every watched ticker with its market, in file order.

    Returns an empty list rather than an error when the file is missing: a
    picker with no suggestions still accepts typing, so a missing watchlist
    degrades the control rather than breaking the page.
    """
    from market_lab.watchlist import load_watchlist

    try:
        tickers = load_watchlist()
    except Exception as exc:
        logger.warning("watchlist unavailable: %s", exc)
        return {"tickers": [], "detail": f"watchlist unavailable: {type(exc).__name__}"}

    return {
        "tickers": [
            {"ticker": t.ticker, "market": t.market, "name": t.name}
            for t in tickers
        ],
        "detail": None,
    }

"""FastAPI routes over the ASIC short-position feed.

Thin, like `wordcloud_routes`: `data.asic_shorts` owns the fetching, the cache
and the arithmetic. What is decided here is only request-shaped -- serve from
cache, or spend the network.

The split matters. Reading is cache-only and instant; refreshing is the one
path that downloads, and it is a POST because it writes to disk. A GET that
quietly fetched a year of reports would make an ordinary page load cost
minutes the first time someone opened it.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from market_lab.data.asic_shorts import (
    is_asx,
    normalise_code,
    refresh_cache,
    short_trend,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/shorts")

# A day's positions are published four business days later, so the feed can
# only ever move once a day. Thirty days is a month of catch-up for a laptop
# that was closed, and still nothing on a warm cache.
_DEFAULT_REFRESH_DAYS = 30
_MAX_REFRESH_DAYS = 800


def _as_dict(trend) -> dict:
    p = trend.position
    return {
        "code": p.code,
        "name": p.name,
        "report_date": str(p.report_date),
        "report_lag_days": p.report_lag_days,
        "percent": p.percent,
        "short_shares": p.short_shares,
        "shares_on_issue": p.shares_on_issue,
        "rank": p.rank,
        "reported_products": p.reported_products,
        "change_1w": trend.change_1w,
        "change_1m": trend.change_1m,
        "change_3m": trend.change_3m,
        "percentile": trend.percentile,
        "observations": trend.observations,
    }


@router.get("")
def get_short_interest(symbol: str = Query(...)) -> dict:
    """Reported short interest for one symbol, from cache.

    `covered: false` is the honest answer for a US ticker -- the feed is
    ASX-only, and saying so is different from saying nobody is short.

    `reported: false` means the product is not in the latest report at all.
    Only products with a reported position appear, so that is "nothing
    reported", never "zero shorted".
    """
    symbol = symbol.strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    if not is_asx(symbol):
        return {"symbol": symbol, "covered": False, "reported": False,
                "detail": "ASIC's feed covers ASX-listed products only"}

    try:
        trend = short_trend(symbol, days=400)
    except Exception as exc:
        logger.exception("short interest failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"ASIC feed unavailable: {exc}") from exc

    if trend is None:
        return {
            "symbol": symbol, "covered": True, "reported": False,
            "code": normalise_code(symbol),
            "detail": "no position reported -- which is not the same as none held short",
        }
    return {"symbol": symbol, "covered": True, "reported": True, **_as_dict(trend)}


@router.post("/refresh")
def refresh(days: int = Query(_DEFAULT_REFRESH_DAYS, ge=1, le=_MAX_REFRESH_DAYS)) -> dict:
    """Top up the report cache, and say what it now holds.

    Bounded rather than open-ended: a full backfill is ~300 requests and
    belongs in `scripts/refresh_asic_shorts.py --days 400`, not behind a
    button someone might hold down.
    """
    try:
        return refresh_cache(days=days)
    except Exception as exc:
        logger.exception("ASIC refresh failed")
        raise HTTPException(status_code=502, detail=f"refresh failed: {exc}") from exc

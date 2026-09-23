"""FastAPI routes over the short-position feeds -- ASIC for ASX, moomoo for US.

Thin, like `wordcloud_routes`: `data.asic_shorts` owns the fetching, the cache
and the arithmetic. What is decided here is only request-shaped -- serve from
cache, or spend the network.

The split matters. Reading is cache-only and instant; refreshing is the one
path that downloads, and it is a POST because it writes to disk. A GET that
quietly fetched a year of reports would make an ordinary page load cost
minutes the first time someone opened it.

**Two regimes behind one shape.** ASIC's disclosure regime and the US
consolidated report are different instruments -- different publication lags,
different denominators, no shared ranking -- so every response says which
`source` it came from and the panel labels it. What they do share is the
question they answer, which is why they share an envelope: a level, where
that level sits in its own history, and which way it is moving. Fields with
no counterpart (ASIC's cross-market rank) are simply absent rather than
faked, and the US extras (days to cover, today's short share of volume) ride
alongside.

The US path reads live from the gateway rather than from disk, so it has no
refresh button: there is no cache to top up.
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
        return _us_short_interest(symbol)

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
    return {"symbol": symbol, "covered": True, "reported": True,
            "source": "ASIC", **_as_dict(trend)}


def _us_short_interest(symbol: str) -> dict:
    """The moomoo path, for anything ASIC does not cover.

    Coverage is decided by `data.coverage` rather than here, so a market
    moomoo also cannot serve (mainland listings, and anything AU) gets the
    same honest `covered: false` the ASIC branch used to give every US name.
    """
    from market_lab.data import coverage as cov
    from market_lab.data.moomoo_positioning import us_short_trend

    gate = cov.coverage(cov.SHORT_INTEREST, symbol)
    if not gate.covered:
        return {"symbol": symbol, "covered": False, "reported": False,
                "detail": gate.reason}

    from . import moomoo_routes

    try:
        trend = us_short_trend(moomoo_routes._quote(), _gateway_code(symbol))
    except Exception as exc:
        logger.exception("moomoo short interest failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"gateway unavailable: {exc}") from exc

    if trend is None:
        return {"symbol": symbol, "covered": True, "reported": False, "source": "moomoo",
                "detail": "nothing reported for this symbol -- not the same as none held short"}
    return {"symbol": symbol, "covered": True, "reported": True, "source": "moomoo", **trend}


def _gateway_code(symbol: str) -> str:
    """The ledger's bare ticker as the gateway's qualified code."""
    from market_lab.data.router import _to_futu_code, market_of

    return _to_futu_code(symbol, market_of(symbol))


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

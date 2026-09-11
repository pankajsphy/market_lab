"""FastAPI routes over the wave entry zones (Wave Analysis lesson 13).

Thin, like `shorts_routes`: `core.wave_entries` owns the projection and the
walk-forward. What is decided here is request-shaped -- which frame to read,
and whether to hide the zones the rules have already discarded.

Serves only *live* entries by default. An invalidated zone is a level the
count itself threw away, and a panel listing them is the "counts requiring
constant relabeling" the lesson names as a thing it refuses to support.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/wave-entries")

# Long enough for a daily count to have room to form, short enough that the
# zones on screen are about the market as it is now.
_DEFAULT_LOOKBACK = 730


@router.get("")
def get_wave_entries(
    symbol: str = Query(...),
    ktype: str = Query("daily"),
    lookback_days: int = Query(_DEFAULT_LOOKBACK, ge=60, le=3000),
    include_invalidated: bool = False,
    limit: int = Query(8, ge=1, le=100),
) -> dict:
    """Live wave entry zones for one symbol.

    Each carries the Elliott rule that invalidates it, because the lesson's
    whole claim is that the invalidation -- not the label -- is what makes a
    count tradeable.

    `status` distinguishes pending, reached and confirmed and the UI must not
    collapse them: measured on this watchlist, a zone merely reached wins
    49.6% while a zone reached *and* followed by a lower-degree change of
    character wins 63.0%.
    """
    symbol = symbol.strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")

    from market_lab.core.structure import find_swings
    from market_lab.core.wave_entries import find_wave_entries, live_entries

    from .chart_service import _fetch_ohlcv_with_timeout

    try:
        df = _fetch_ohlcv_with_timeout(symbol, ktype, lookback_days)
    except Exception as exc:
        logger.exception("wave entries: fetch failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"could not fetch bars: {exc}") from exc

    if df is None or df.empty:
        return {"symbol": symbol, "ktype": ktype, "entries": [], "detail": "no bars"}

    df.columns = [str(c).lower() for c in df.columns]
    try:
        found = find_wave_entries(df, find_swings(df, lookback=3))
    except Exception as exc:
        logger.exception("wave entries failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"wave entries failed: {exc}") from exc

    entries = found if include_invalidated else live_entries(found)
    last = float(df["close"].iloc[-1])

    def distance(entry) -> float:
        if entry.zone_low <= last <= entry.zone_high:
            return 0.0
        return min(abs(last - entry.zone_low), abs(last - entry.zone_high)) / last * 100

    # **Nearest price first, not confirmed first.** A confirmed entry is one
    # that already fired -- price has left the zone by definition -- so
    # ranking by status buries the pending zone 3% away under eight historical
    # ones 20% away. Distance is what makes a zone worth watching; `status` is
    # what makes it worth taking, and the panel shows both.
    entries = sorted(entries, key=distance)
    total = len(entries)
    entries = entries[:limit]

    return {
        "symbol": symbol,
        "ktype": ktype,
        "last": last,
        "total": total,
        "entries": [
            {
                "kind": e.kind,
                "direction": e.direction,
                "zone_low": e.zone_low,
                "zone_high": e.zone_high,
                "deep_edge": e.deep_edge,
                "invalidation": e.invalidation,
                "target": e.target,
                "target_basis": e.target_basis,
                "rule": e.detail.get("rule", ""),
                "status": e.status,
                "depth": e.depth,
                "knowable_at": str(e.knowable_at),
                "reached_at": str(e.reached_at) if e.reached_at else None,
                "confirmed_at": str(e.confirmed_at) if e.confirmed_at else None,
                # How far price sits from the zone, as a share of the zone's
                # own width -- 0 means inside it.
                "distance_pct": distance(e),
            }
            for e in entries
        ],
    }

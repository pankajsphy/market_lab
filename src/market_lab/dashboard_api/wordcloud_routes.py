"""FastAPI routes over the news/community word cloud.

Thin: `data.word_cloud` owns the fetching, the archive and the term counting.
This decides only whether to serve the cached cloud or rebuild it, because
that is a request-shaped question rather than a data one.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from market_lab.data.word_cloud import archive_size, build_word_cloud, cached_word_cloud

router = APIRouter(prefix="/api/wordcloud")


@router.get("")
def get_word_cloud(
    symbol: str,
    period: str = Query("daily", pattern="^(daily|weekly)$"),
    refresh: bool = False,
) -> dict:
    """Term frequencies for `symbol` over the daily or weekly window.

    Serves the cached cloud when it is still fresh; `refresh=true` forces a
    rebuild from the live sources. Rebuilding reaches a public endpoint that
    is often slow, so it is never the default for a page load.
    """
    if not symbol.strip():
        raise HTTPException(status_code=400, detail="symbol is required")

    if not refresh:
        hit = cached_word_cloud(symbol, period)
        if hit is not None:
            return {"cached": True, "archive_items": archive_size(symbol), **_as_dict(hit)}

    cloud = build_word_cloud(symbol, period, refresh=True)
    return {"cached": False, "archive_items": archive_size(symbol), **_as_dict(cloud)}


def _as_dict(cloud) -> dict:
    from dataclasses import asdict

    return asdict(cloud)

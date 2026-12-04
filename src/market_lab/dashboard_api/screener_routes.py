"""FastAPI routes over the screener: reading its saved runs, and starting a
new one.

Reads are thin CRUD over `ScreenerDB`, the same shape as `annotations_routes`
and `cards_routes`. Starting a run is not: scoring the universe fetches
fundamentals and bars for every ticker in it, which takes minutes -- far too
long to hold an HTTP request open. So `POST /runs` starts a background thread
and returns immediately, and the UI polls `GET /job` for the outcome.

A daemon thread rather than FastAPI's BackgroundTasks: those run inside the
worker after the response is sent, so a multi-minute job would occupy a
request worker for its whole duration.

`scripts/run_screener.py` remains a supported entrypoint and writes the same
table the same way -- this is a second door onto the same pipeline, not a
replacement.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any, Optional

import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from market_lab.screener.db import ScreenerDB
from market_lab.screener.pipeline import results_to_dataframe, run_screener

router = APIRouter(prefix="/api/screener")

_db = ScreenerDB()

# --------------------------------------------------------------- run job

# One run at a time, process-wide. The pipeline fans out across the universe
# with its own worker pool and hits the same rate-limited providers the charts
# use; two concurrent runs would fight each other for no gain.
_job_lock = threading.Lock()
_job: dict[str, Any] = {"status": "idle"}


class RunRequest(BaseModel):
    """Mirrors the flags on `scripts/run_screener.py`."""

    top_k: int = Field(20, ge=1, le=500)
    # None means the whole universe; a small number is the bounded smoke test.
    universe_limit: Optional[int] = Field(None, ge=1, le=5000)
    force_refresh_fundamentals: bool = False


def _run(params: RunRequest) -> None:
    started = time.time()
    try:
        results = run_screener(
            top_k=params.top_k,
            universe_limit=params.universe_limit,
            force_refresh_fundamentals=params.force_refresh_fundamentals,
        )
        if not results:
            _job.update(
                status="done", rows=0, run_date=None,
                message="No tickers passed the fundamental filters. Nothing saved.",
                elapsed=round(time.time() - started, 1),
            )
            return

        df = results_to_dataframe(results)
        run_date = pd.Timestamp.now(tz="UTC").date().isoformat()
        _db.save_run(run_date, df, pd.Timestamp.now(tz="UTC").isoformat())
        _job.update(
            status="done", rows=len(df), run_date=run_date,
            message=f"Saved {len(df)} ranked results for {run_date}.",
            elapsed=round(time.time() - started, 1),
        )
    except Exception as exc:  # a failed scan must not kill the API process
        _job.update(
            status="failed", error=f"{type(exc).__name__}: {exc}"[:400],
            elapsed=round(time.time() - started, 1),
        )


@router.post("/runs")
def start_run(body: RunRequest) -> dict:
    """Kick off a scan. 409 if one is already going."""
    with _job_lock:
        if _job.get("status") == "running":
            raise HTTPException(status_code=409, detail="A screener run is already in progress.")
        _job.clear()
        _job.update(
            status="running",
            started_at=pd.Timestamp.now(tz="UTC").isoformat(),
            params=body.model_dump(),
        )
        threading.Thread(target=_run, args=(body,), daemon=True).start()
    return dict(_job)


@router.get("/job")
def get_job() -> dict:
    """Current or most recent run's state. `status` is one of idle, running,
    done, failed."""
    return dict(_job)


def _rows(df) -> list[dict]:
    """DataFrame -> JSON-safe records.

    NaN has to become None on the way out: it's a float as far as pandas is
    concerned, but it isn't valid JSON, and a screener run legitimately has
    gaps (a ticker with no sector, no market cap). numpy scalars need
    unboxing for the same reason.
    """
    records = []
    for row in df.to_dict(orient="records"):
        clean = {}
        for key, value in row.items():
            if hasattr(value, "item"):  # numpy scalar
                value = value.item()
            if isinstance(value, float) and math.isnan(value):
                value = None
            clean[key] = value
        records.append(clean)
    return records


@router.get("/runs")
def get_runs() -> list[str]:
    """Every saved run date, newest first."""
    return _db.list_run_dates()


@router.get("/runs/{run_date}")
def get_run(run_date: str) -> list[dict]:
    df = _db.get_run(run_date)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"No screener run for {run_date!r}")
    return _rows(df)


# ------------------------------------------------------------ squeeze scores
# A second, much cheaper screen: the circulated squeeze score (short interest
# points + days-to-cover points) for the whole US market from moomoo's short
# rank (a few seconds, rank budget 60/30s), or for the watchlist one report at
# a time (~1 minute at the short-interest budget). Run in a thread like the
# main screener so the watchlist pass does not hold a request open; the
# latest result per source is stored and served until the next run.

_squeeze_lock = threading.Lock()
_squeeze_job: dict[str, Any] = {"status": "idle"}


def _squeeze_run(source: str, k: int) -> None:
    from moomoo import OpenQuoteContext

    from market_lab.data.router import market_of
    from market_lab.probabilities.squeeze import SqueezeStore, screen_market, screen_symbols
    from market_lab.watchlist import load_watchlist

    started = time.time()
    from market_lab.data.gateway import quote_endpoint

    host, port = quote_endpoint()
    ctx = OpenQuoteContext(host=host, port=port)
    try:
        if source == "market":
            rows = screen_market(ctx, k)
        else:
            rows = screen_symbols(ctx, [t.ticker for t in load_watchlist() if market_of(t.ticker) == "US"])[:k]
        SqueezeStore().save_screen(source, rows)
        _squeeze_job.update(status="done", rows=len(rows), elapsed=round(time.time() - started, 1))
    except Exception as exc:
        _squeeze_job.update(status="failed", error=f"{type(exc).__name__}: {exc}"[:400],
                            elapsed=round(time.time() - started, 1))
    finally:
        ctx.close()


@router.post("/squeeze")
def start_squeeze(source: str = "market", k: int = 50) -> dict:
    if source not in ("market", "watchlist"):
        raise HTTPException(status_code=422, detail="source is 'market' or 'watchlist'")
    k = max(1, min(k, 500))
    with _squeeze_lock:
        if _squeeze_job.get("status") == "running":
            raise HTTPException(status_code=409, detail="A squeeze screen is already running.")
        _squeeze_job.clear()
        _squeeze_job.update(status="running", source=source, k=k)
        threading.Thread(target=_squeeze_run, args=(source, k), daemon=True).start()
    return dict(_squeeze_job)


@router.get("/squeeze/job")
def squeeze_job() -> dict:
    return dict(_squeeze_job)


@router.get("/squeeze")
def get_squeeze(source: str = "market") -> dict:
    """The latest stored screen, with what the score bands have been worth."""
    from market_lab.probabilities.squeeze import SqueezeStore

    store = SqueezeStore()
    frame = store.latest_screen(source)
    stats = store.latest_stats()
    measured = None
    if not stats.empty:
        s = stats[(stats["period"] == "all") & stats["dimension"].isin(["all", "score_band"])]
        measured = {"run_date": str(s["run_date"].iloc[0]) if not s.empty else None,
                    "bands": _rows(s[["dimension", "band", "n", "hits", "rate", "lb", "base_rate", "tickers", "thin"]])}
    rows = _rows(frame.drop(columns=["screened_at", "source"])) if not frame.empty else []
    return {
        "source": source,
        "screened_at": None if frame.empty else frame["screened_at"].iloc[0],
        "rows": rows,
        "capped": (rows[0].get("capped_total") if rows and rows[0].get("capped_total") is not None
                   else sum(1 for r in rows if r["score"] == 100)),
        "measured": measured,
    }

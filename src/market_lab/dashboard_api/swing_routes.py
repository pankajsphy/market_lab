"""Daily swing plans: measured levels, written up by Claude, kept per session.

The Swing plans page shows, for each ticker, the plan written from its last
completed session: a level table, a pullback setup and a breakout setup with
their invalidation and target zones, and the caveats. Plans are written by the
scheduled `swing_plans` task after the close and by the page's Refresh button.

**Measured first, written second.** `core.swing_profile` computes every
number -- ATR, the averages and their slopes, the level ladder, gap risk, beta
-- and the plan is written from those plus the key-level, liquidity,
accumulation, short-interest, edge and news blocks the brief already uses. The
prompt (`claude_bridge._SWING_SHAPE`) forbids a price that is not in that
context, so the prose can be wrong about what a level means but not about
where it is.

**One refresh at a time.** A plan is a fresh Claude session of about a minute;
a second press while one is running queues its tickers behind the first
rather than starting a parallel batch against the same CLI and rate limits.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from market_lab.core import accumulation, swing_profile

from .claude_bridge import ClaudeUnavailableError, bridge, cli_available
from .swing_plans_db import SwingPlansDB

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/swing", tags=["swing"])

plans_db = SwingPlansDB()

_MARKET = {"AU": ("^AXJO", "the S&P/ASX 200"), "US": ("SPY", "SPY (the S&P 500)")}

_REQUEST = (
    "Write the swing plan for this ticker, in the shape given, from the CONTEXT "
    "above. Where a row or setup has no level behind it, say so in one line "
    "rather than filling it."
)


def measure(symbol: str) -> tuple[dict, str]:
    """The swing profile for `symbol`'s last completed session, and the market its beta is against."""
    from . import accumulation_routes as acc

    bars = accumulation.completed_sessions(acc._bars(symbol), symbol)
    index, name = _MARKET[accumulation.market(symbol)]
    try:
        market = acc._benchmark_bars(index, symbol)
    except Exception:
        logger.exception("swing: market bars %s failed for %s", index, symbol)
        market = pd.DataFrame()
    return swing_profile.profile(bars, market if not market.empty else None), name


def context(symbol: str, profile: dict, market_name: str) -> list[str]:
    """The plan's CONTEXT: the profile first, then the blocks the brief already gathers."""
    from . import claude_routes as cr

    blocks = [
        swing_profile.lines(profile, market_name=market_name),
        cr._key_levels(symbol),
        cr._liquidity_pools(symbol),
        cr._smc_read(symbol),
        cr._accumulation(symbol),
        cr._shorts(symbol),
        cr._edges(symbol),
        cr._quote_and_estimates_lines(symbol),
        cr._news(symbol),
    ]
    out: list[str] = []
    for block in blocks:
        if block:
            out += block + [""]
    return out


@dataclass
class PlanResult:
    symbol: str
    saved: bool
    plan_id: int | None = None
    title: str = ""
    error: str | None = None
    duration_ms: int | None = None


def write_plan(symbol: str) -> PlanResult:
    """Measure, write and save one plan. Saved only when the turn succeeded."""
    from .claude_routes import _turn_failed

    symbol = symbol.strip().upper()
    if not cli_available():
        return PlanResult(symbol, False, error="the `claude` CLI is not on PATH")
    try:
        profile, market_name = measure(symbol)
    except Exception as exc:
        logger.exception("swing: profile failed for %s", symbol)
        return PlanResult(symbol, False, error=f"no price history: {exc}")

    try:
        gathered = context(symbol, profile, market_name)
    except Exception as exc:
        logger.exception("swing: context failed for %s", symbol)
        gathered = swing_profile.lines(profile, market_name=market_name) + [f"(other blocks unavailable: {exc})"]
    prompt = f"CONTEXT (swing plan for {symbol}, gathered by market_lab)\n" + "\n".join(gathered) + f"\n\n{_REQUEST}"

    parts: list[str] = []
    failed: str | None = None
    duration = None
    try:
        for event in bridge.ask(prompt, session_id=None, mode="swing"):
            if event.get("type") == "text":
                parts.append(event.get("text", ""))
            elif _turn_failed(event):
                failed = str(event.get("error") or "the turn ended in an error")
            if event.get("type") == "done":
                duration = event.get("duration_ms")
    except ClaudeUnavailableError as exc:
        failed = str(exc)

    text = "".join(parts)
    if failed or not text.strip():
        return PlanResult(symbol, False, error=failed or "empty response", duration_ms=duration)
    try:
        plan_id = plans_db.add(symbol, text, profile, duration_ms=duration)
    except Exception as exc:
        logger.exception("swing: could not store plan for %s", symbol)
        return PlanResult(symbol, False, error=f"written but not saved: {exc}", duration_ms=duration)
    return PlanResult(symbol, True, plan_id=plan_id, title=plans_db.get(plan_id)["title"], duration_ms=duration)


def universe() -> list[str]:
    """The tickers 'Refresh all' writes: the swing_plans task's own list, else what is held."""
    from market_lab.tasks.db import TaskDB
    from market_lab.tasks.kinds import SwingPlansParams, held_tickers, swing_targets
    from market_lab.tasks.service import list_tasks

    try:
        for task in list_tasks(TaskDB()):
            if task["kind"] == "swing_plans":
                return swing_targets(SwingPlansParams.model_validate(task["params"]))
    except Exception:
        logger.exception("swing: could not read the swing_plans task")
    return held_tickers()


# ------------------------------------------------------------------ refresh job

_lock = threading.Lock()
_job: dict = {"running": False, "queue": [], "current": None, "done": [], "failed": [],
              "started_at": None, "finished_at": None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def job_state() -> dict:
    with _lock:
        return {**_job, "queue": list(_job["queue"]), "done": list(_job["done"]), "failed": list(_job["failed"])}


def _work() -> None:
    while True:
        with _lock:
            if not _job["queue"]:
                _job.update(running=False, current=None, finished_at=_now())
                return
            symbol = _job["queue"].pop(0)
            _job["current"] = symbol
        try:
            result = write_plan(symbol)
        except Exception as exc:  # never leave the job marked running
            logger.exception("swing: plan for %s raised", symbol)
            result = PlanResult(symbol, False, error=str(exc))
        with _lock:
            if result.saved:
                _job["done"].append({"symbol": symbol, "plan_id": result.plan_id, "title": result.title})
            else:
                _job["failed"].append({"symbol": symbol, "error": result.error})


def start_refresh(symbols: list[str]) -> dict:
    """Queue `symbols`; start the worker if it is idle. Already-queued tickers are not added twice."""
    with _lock:
        if not _job["running"]:
            _job.update(running=True, queue=[], current=None, done=[], failed=[],
                        started_at=_now(), finished_at=None)
            threading.Thread(target=_work, name="swing-plans", daemon=True).start()
        for s in symbols:
            if s not in _job["queue"] and s != _job["current"]:
                _job["queue"].append(s)
    return job_state()


# ----------------------------------------------------------------------- routes


class RefreshRequest(BaseModel):
    symbols: list[str] | None = Field(None, description="Empty to refresh every ticker in the universe.")


@router.get("/plans")
def list_plans() -> dict:
    try:
        tickers = universe()
    except Exception:
        logger.exception("swing: universe failed")
        tickers = []
    return {"plans": plans_db.latest(), "universe": tickers, "job": job_state()}


@router.get("/plans/{plan_id}")
def get_plan(plan_id: int) -> dict:
    plan = plans_db.get(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="no such plan")
    return plan


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int) -> dict:
    if not plans_db.delete(plan_id):
        raise HTTPException(status_code=404, detail="no such plan")
    return {"id": plan_id, "deleted": True}


@router.get("/history")
def history(symbol: str = Query(..., min_length=1)) -> dict:
    symbol = symbol.strip().upper()
    return {"symbol": symbol, "plans": plans_db.history(symbol)}


@router.get("/profile")
def get_profile(symbol: str = Query(..., min_length=1)) -> dict:
    """The measured numbers alone, fresh -- no Claude, a second or two."""
    symbol = symbol.strip().upper()
    try:
        profile, market_name = measure(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("swing: profile failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"price data unavailable: {exc}") from exc
    return {"symbol": symbol, "market": market_name, **profile}


@router.get("/refresh")
def refresh_state() -> dict:
    return job_state()


@router.post("/refresh")
def refresh(req: RefreshRequest) -> dict:
    if not cli_available():
        raise HTTPException(status_code=503,
                            detail="the `claude` CLI is not on PATH -- install Claude Code to write plans")
    symbols = [s.strip().upper() for s in (req.symbols or []) if s and s.strip()] or universe()
    if not symbols:
        raise HTTPException(status_code=400,
                            detail="nothing to refresh: no tickers given, no swing_plans task, and nothing held")
    return start_refresh(symbols)

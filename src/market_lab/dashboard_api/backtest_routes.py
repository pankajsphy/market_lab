"""Backtest a grid of setups against a grid of timeframes, for one ticker.

The Analysis page's Backtesting tab. Nothing else in the repo does N setups x M
timeframes: `analyze_ticker` runs every setup but only on daily/swing, and the
`setup-backtest` skill runs one setup across its own horizons.

**Why this is not another `/api/skills/run`.** That route is synchronous with a
300-second cap and shells out to a fresh subprocess per call, so a 5x3 grid
would be fifteen subprocesses and fifteen uncached fetches. Here the work runs
on a daemon thread and the frame is fetched **once per timeframe** and reused
across every setup on it -- the structure `run_probability_sweep.py` already
uses, which makes that same grid three fetches.

**Nothing is written to `probabilities.db`.** These are ad-hoc runs on one
ticker; the sweep's table is the measured record that Ask Claude and the
Analysis page read from, and its unique key has no cost column, so a
cost-aware row would silently overwrite a gross one. That is a real
data-integrity bug (see `docs/research_rigour.md`), and the way not to hit it
is to not store these at all.

One global job, following `screener_routes` -- this is a single-user tool and
job ids would be ceremony. Unlike the screener it reports **progress and
partial rows**, because a grid that shows nothing for forty seconds is
indistinguishable from a broken one.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict
from functools import partial
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from market_lab.core.indicators import atr as compute_atr
from market_lab.data.router import market_of
from market_lab.horizons import HORIZONS, resolve
from market_lab.probabilities.measure import EXIT_RULES, measure_setup
from market_lab.strategies.registry import SETUP_REGISTRY
from market_lab.strategies.vp_playbook.backtest.engine import (
    default_stop_fn,
    default_target_fn,
    percent_stop_fn,
    percent_target_fn,
    rr_target_fn,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/backtest")

STOP_MODES = ("atr", "percent")
TARGET_MODES = ("atr", "percent", "rr")

# A grid is setups x timeframes and every cell is a full backtest. This caps
# what one request can ask for -- not for safety, but because a table with
# hundreds of rows is not something anyone reads.
_MAX_CELLS = 120

_job_lock = threading.Lock()
_job: dict[str, Any] = {"status": "idle"}


class RunRequest(BaseModel):
    ticker: str
    setups: list[str] = Field(..., min_length=1)
    horizons: list[str] = Field(..., min_length=1)
    exit_rule: str = "fixed"
    stop_mode: str = "atr"
    stop_value: float = Field(1.0, gt=0, le=100)
    target_mode: str = "atr"
    target_value: float = Field(1.0, gt=0, le=100)
    # Basis points per side. 0 reproduces every stored measurement exactly;
    # anything above it reports net figures alongside the gross ones.
    cost_bps: float = Field(0.0, ge=0, le=500)


@router.get("/catalog")
def catalog() -> dict:
    """Everything the picker needs, including each setup's own horizons.

    `/api/skills` ships the setup keys and the horizon table separately, with
    no link between them -- so a UI cannot tell which setups are valid on a
    chosen timeframe. That link is the whole reason this endpoint exists.
    """
    return {
        "setups": [
            {
                "key": key,
                "name": definition.name,
                "family": definition.family,
                "horizons": list(definition.horizons),
                "notes": definition.notes,
            }
            for key, definition in sorted(SETUP_REGISTRY.items())
        ],
        "horizons": [
            {"key": h.key, "ktype": h.ktype, "lookback_days": h.lookback_days, "note": h.note}
            for h in (HORIZONS[k] for k in HORIZONS)
        ],
        "exit_rules": sorted(EXIT_RULES),
        "stop_modes": list(STOP_MODES),
        "target_modes": list(TARGET_MODES),
        "max_cells": _MAX_CELLS,
    }


def _exit_functions(req: RunRequest):
    """The stop and target callables for the chosen units.

    `rr` needs the stop distance, which `TargetFn`'s signature does not carry;
    `rr_target_fn` therefore takes the stop *function* and recomputes it from
    the same arguments. Both are deterministic, so they cannot disagree.
    """
    if req.stop_mode == "percent":
        stop_fn = partial(percent_stop_fn, pct=req.stop_value)
    else:
        stop_fn = partial(default_stop_fn, atr_mult=req.stop_value)

    if req.target_mode == "percent":
        target_fn = partial(percent_target_fn, pct=req.target_value)
    elif req.target_mode == "rr":
        target_fn = partial(rr_target_fn, stop_fn=stop_fn, reward=req.target_value)
    else:
        target_fn = partial(default_target_fn, atr_mult=req.target_value)

    return stop_fn, target_fn


def _cells(req: RunRequest) -> list[tuple[str, str]]:
    """(horizon, setup) pairs, skipping setups that do not claim the horizon.

    Skipped rather than measured: a setup declares which horizons it is *for*,
    and filling the grid with cells for combinations it never claimed would
    bury the ones it did. Same rule `run_probability_sweep._setups_for` uses.
    """
    return [
        (horizon, setup)
        for horizon in req.horizons
        for setup in req.setups
        if horizon in SETUP_REGISTRY[setup].horizons
    ]


def _run(req: RunRequest, cells: list[tuple[str, str]]) -> None:
    from .chart_service import _fetch_ohlcv_with_timeout

    started = time.monotonic()
    stop_fn, target_fn = _exit_functions(req)
    market = market_of(req.ticker)
    by_horizon: dict[str, list[str]] = {}
    for horizon_key, setup in cells:
        by_horizon.setdefault(horizon_key, []).append(setup)

    try:
        for horizon_key, setups in by_horizon.items():
            horizon = resolve(horizon_key, market)
            # Once per timeframe, reused across every setup on it.
            try:
                df = _fetch_ohlcv_with_timeout(req.ticker, horizon.ktype, horizon.lookback_days)
            except Exception as exc:
                df = None
                fetch_error = f"{type(exc).__name__}: {exc}"
            else:
                fetch_error = None
                if df is not None and not df.empty:
                    df = df.copy()
                    df.columns = [str(c).lower() for c in df.columns]

            atr_series = None
            if df is not None and not df.empty:
                atr_series = compute_atr(df, window=horizon.atr_window)

            for setup in setups:
                if df is None or df.empty or atr_series is None:
                    row = {
                        "setup": setup, "horizon": horizon_key, "ktype": horizon.ktype,
                        "levels": 0, "entered": 0, "note": fetch_error or "no data",
                    }
                else:
                    # `measure_setup` never raises -- a failed detector comes
                    # back as an empty measurement with the reason in `note`,
                    # so no per-cell try/except is needed here.
                    measurement, _, _ = measure_setup(
                        df, atr_series, setup, SETUP_REGISTRY[setup].detect_fn, horizon,
                        exit_rule=req.exit_rule,
                        stop_atr_mult=req.stop_value if req.stop_mode == "atr" else 1.0,
                        target_atr_mult=req.target_value if req.target_mode == "atr" else 1.0,
                        stop_fn=stop_fn, target_fn=target_fn, cost_bps=req.cost_bps,
                    )
                    # `stop_atr_mult`/`target_atr_mult` on the measurement are
                    # 1.0 whenever the units were percent or R, because those
                    # exits do not go through the ATR path at all. Carrying the
                    # chosen units explicitly keeps the row self-describing --
                    # otherwise it reads as a 1 ATR / 1 ATR run that it was not.
                    row = {
                        **asdict(measurement),
                        "ktype": horizon.ktype,
                        "name": SETUP_REGISTRY[setup].name,
                        "stop": f"{req.stop_value:g}{'%' if req.stop_mode == 'percent' else ' ATR'}",
                        "target": f"{req.target_value:g}"
                                  + {"percent": "%", "rr": "R", "atr": " ATR"}[req.target_mode],
                    }

                with _job_lock:
                    _job["rows"].append(row)
                    _job["done"] = len(_job["rows"])

        with _job_lock:
            _job["status"] = "done"
            _job["elapsed"] = round(time.monotonic() - started, 1)
    except Exception as exc:  # a failed run must not take the API down with it
        logger.exception("backtest grid failed")
        with _job_lock:
            _job["status"] = "failed"
            _job["error"] = f"{type(exc).__name__}: {exc}"[:400]
            _job["elapsed"] = round(time.monotonic() - started, 1)


@router.post("/runs")
def start_run(body: RunRequest) -> dict:
    ticker = body.ticker.strip().upper()
    if not ticker:
        raise HTTPException(status_code=400, detail="ticker is required")
    body = body.model_copy(update={"ticker": ticker})

    unknown = [s for s in body.setups if s not in SETUP_REGISTRY]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown setup(s): {', '.join(sorted(unknown))}")
    bad_horizons = [h for h in body.horizons if h not in HORIZONS]
    if bad_horizons:
        raise HTTPException(status_code=400, detail=f"unknown horizon(s): {', '.join(bad_horizons)}")
    if body.exit_rule not in EXIT_RULES:
        raise HTTPException(status_code=400, detail=f"unknown exit rule {body.exit_rule!r}")
    if body.stop_mode not in STOP_MODES:
        raise HTTPException(status_code=400, detail=f"stop_mode must be one of {STOP_MODES}")
    if body.target_mode not in TARGET_MODES:
        raise HTTPException(status_code=400, detail=f"target_mode must be one of {TARGET_MODES}")

    cells = _cells(body)
    if not cells:
        raise HTTPException(
            status_code=400,
            detail="no setup in that selection declares any of those timeframes",
        )
    if len(cells) > _MAX_CELLS:
        raise HTTPException(
            status_code=400,
            detail=f"{len(cells)} combinations requested; the cap is {_MAX_CELLS}",
        )

    with _job_lock:
        if _job.get("status") == "running":
            raise HTTPException(status_code=409, detail="a backtest is already running")
        _job.clear()
        _job.update({
            "status": "running",
            "ticker": ticker,
            "params": body.model_dump(),
            "total": len(cells),
            "done": 0,
            "rows": [],
        })
        snapshot = dict(_job)

    threading.Thread(target=_run, args=(body, cells), daemon=True).start()
    return snapshot


@router.get("/job")
def job() -> dict:
    with _job_lock:
        return dict(_job)

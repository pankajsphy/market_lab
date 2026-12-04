"""Option strategy backtests: run, save, reload, and record OpenD quotes.

Thin over `options.backtest.service` and `options.backtest.recordings`, which
carry the rules (from market_lab_sim, where these were a standalone server).
Strategies come from `options.backtest.catalog`, which the page reads from
`/strategies` to build its forms. Errors keep that server's mapping: a bad
request is 400 with the reason, an unreachable gateway 503, a missing run or
recording 404, and a second comparison while one runs is 409 -- the engines
are CPU-bound and one at a time is plenty for a local app.

Nothing here places an order: the OpenD calls are quote reads, and a
"recording" samples the chosen contracts' quotes to local CSVs.
"""

from __future__ import annotations

import threading
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse

from market_lab.forecasting.distribution.data.storage import json_safe
from market_lab.options.backtest import catalog, service

router = APIRouter(prefix="/api/options/backtest", tags=["options-backtest"])

_run_lock = threading.Lock()
_gateway = None
_recordings = None
_state_lock = threading.Lock()


def _opend():
    """The quote reader and the recorder, created on first use."""
    global _gateway, _recordings
    with _state_lock:
        if _recordings is None:
            from market_lab.options.backtest.recordings import OpenDData, Recordings

            from market_lab.data.gateway import quote_endpoint

            host, port = quote_endpoint()
            _gateway = OpenDData({"host": host, "port": port})
            _recordings = Recordings(service.ROOT / "recordings", _gateway)
        return _gateway, _recordings


def close() -> None:
    """Stop a recording thread on shutdown; its files are already on disk."""
    if _recordings is not None:
        _recordings.close()


def _fail(exc: Exception):
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, RuntimeError):
        raise HTTPException(503, str(exc)) from exc
    if isinstance(exc, (ValueError, TypeError, KeyError, AttributeError)):
        raise HTTPException(400, str(exc)) from exc
    if isinstance(exc, OSError):
        raise HTTPException(404, "That run or recording is unavailable.") from exc
    raise exc


# ----------------------------------------------------------------- runs


@router.get("/strategies")
def strategies() -> dict:
    return {"groups": list(catalog.GROUPS), "strategies": catalog.listing()}



@router.post("/run")
def run(payload: dict[str, Any] = Body(...)) -> Any:
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(409, "A comparison is already running. Try again when it finishes.")
    try:
        recordings = _opend()[1] if payload.get("mode") == "opend" else None
        summary, ledger = service.run_comparison(payload, recordings=recordings)
        return json_safe(service.save_run(summary, ledger))
    except Exception as exc:  # mapped to a status, never a bare 500 for a bad request
        _fail(exc)
    finally:
        _run_lock.release()


@router.get("/runs")
def runs() -> list[dict]:
    return json_safe(service.list_runs())


@router.get("/runs/{run_id}")
def run_detail(run_id: str) -> Any:
    try:
        return json_safe(service.load_run(run_id))
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "This saved run is unavailable.") from exc


@router.get("/runs/{run_id}/{name}")
def run_download(run_id: str, name: str):
    try:
        path = service.run_file(run_id, name)
    except (OSError, ValueError) as exc:
        raise HTTPException(404, "This saved run is unavailable.") from exc
    return FileResponse(path, filename=name, media_type="text/csv" if name.endswith(".csv") else "application/json")


@router.get("/examples/{name}", response_class=PlainTextResponse)
def example(name: str, strategy: str = "strangle", option_type: str | None = None, long_count: str | None = None,
            short_count: str | None = None, capital_basis: str | None = None):
    query = {k: v for k, v in {"strategy": strategy, "option_type": option_type, "long_count": long_count,
                                "short_count": short_count, "capital_basis": capital_basis}.items() if v is not None}
    try:
        text = service.example_csv(name, query)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "Choose a valid strategy and contract ratio before downloading samples.") from exc
    return PlainTextResponse(text, media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="synthetic_{name}"'})


# --------------------------------------------------------------- OpenD


@router.get("/opend/stocks")
def stocks(query: str = Query("")):
    try:
        return json_safe(_opend()[0].stocks(query))
    except Exception as exc:
        _fail(exc)


@router.get("/opend/expiries")
def expiries(symbol: str = Query("")):
    try:
        return json_safe(_opend()[0].expiries(symbol))
    except Exception as exc:
        _fail(exc)


@router.get("/opend/chain")
def chain(symbol: str = Query(""), expiry: str | None = None):
    try:
        return json_safe(_opend()[0].chain(symbol, expiry))
    except Exception as exc:
        _fail(exc)


@router.post("/opend/preview")
def preview(payload: dict[str, Any] = Body(...)):
    try:
        return json_safe(_opend()[0].preview(payload))
    except Exception as exc:
        _fail(exc)


@router.get("/opend/recordings")
def recordings():
    try:
        return json_safe(_opend()[1].history())
    except Exception as exc:
        _fail(exc)


@router.get("/opend/recordings/{recording_id}")
def recording(recording_id: str):
    try:
        return json_safe(_opend()[1].get(recording_id))
    except Exception as exc:
        _fail(exc)


@router.get("/opend/recordings/{recording_id}/{name}.csv")
def recording_file(recording_id: str, name: str):
    if name not in ("quotes", "entries", "sessions"):
        raise HTTPException(404, "Unknown recording file.")
    try:
        path = _opend()[1]._folder(recording_id) / f"{name}.csv"
        if not path.is_file():
            raise OSError(path)
    except Exception as exc:
        _fail(exc)
    return FileResponse(path, filename=f"opend_{name}.csv", media_type="text/csv")


@router.post("/opend/recordings/start")
def start(payload: dict[str, Any] = Body(...)):
    try:
        return json_safe(_opend()[1].start(payload))
    except Exception as exc:
        _fail(exc)


@router.post("/opend/recordings/stop")
def stop(payload: dict[str, Any] = Body(...)):
    try:
        return json_safe(_opend()[1].stop(payload.get("recording_id")))
    except Exception as exc:
        _fail(exc)

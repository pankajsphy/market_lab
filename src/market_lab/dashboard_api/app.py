"""FastAPI backend for the React indicator-explorer dashboard.

Routers, each carrying its own `/api/...` prefix:
    (this module)       -- GET /api/indicators (the static catalog for the
                           picker UI) and GET /api/chart (a fully-composed
                           Plotly figure for a symbol + selected indicators)
    portfolio_routes    -- /api/portfolio/... holdings, summary, performance,
                           and CRUD over trades/dividends/cash
    annotations_routes  -- /api/annotations, user-drawn shapes per chart
    cards_routes        -- /api/tabs and /api/cards, the dashboard's saved
                           tabs and the chart cards on them
    screener_routes     -- /api/screener/runs, read-only views of the
                           weekend batch job's saved runs
    skills_routes       -- /api/skills, running the analysis skills'
                           scripts (ticker-analysis, setup-backtest)
    moomoo_routes       -- /api/moomoo/..., live broker account, positions,
                           order book and snapshots from the OpenD gateway
    claude_routes       -- /api/claude/..., questions about the chart on
                           screen, answered by a persistent Claude Code CLI
    wordcloud_routes    -- /api/wordcloud, what a ticker's news and community
                           chatter is about, daily or weekly

This backend does all indicator detection and chart composition itself
(reusing `core.plotly_charts.build_interactive_chart` exactly as the
Streamlit screener does) -- the React frontend only renders the returned
Plotly figure via react-plotly.js; no indicator-drawing logic is duplicated
in JavaScript.

Dev usage:
    uv run uvicorn market_lab.dashboard_api.app:app --reload --port 8000
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

# Loaded before anything reads os.environ. The repo keeps its secrets and
# gateway ports in .env (MOOMOO_TRADE_PASSWORD_MD5, MOOMOO_OPEND_PORT_<NAME>),
# and nothing here used to read it -- scripts that called load_dotenv()
# themselves worked while the running server silently saw an unconfigured
# second broker gateway. Module scope, not startup, because `moomoo_routes`
# reads its host/port at import time.
from dotenv import load_dotenv

load_dotenv()

import plotly.io as pio  # noqa: E402
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from .annotations_routes import router as annotations_router
from .cards_routes import router as cards_router
from .claude_bridge import bridge as _claude_bridge
from .claude_routes import router as claude_router
from .chart_service import OhlcvTimeoutError, UnknownIndicatorError, build_chart
from .indicators_catalog import INDICATORS
from .moomoo_routes import close_contexts
from .moomoo_routes import router as moomoo_router
from .portfolio_routes import router as portfolio_router
from .screener_routes import router as screener_router
from .shorts_routes import router as shorts_router
from .accumulation_routes import router as accumulation_router
from .swing_routes import router as swing_router
from .options_routes import router as options_router
from .options_sim_routes import router as options_sim_router
from .backtest_routes import router as backtest_router
from .templates_routes import router as templates_router
from .waves_routes import router as waves_router
from .watchlist_routes import router as watchlist_router
from .direction_forecast_routes import router as direction_forecast_router
from .options_backtest_routes import router as options_backtest_router
from .options_backtest_routes import close as close_options_backtest
from .wordcloud_routes import router as wordcloud_router
from .skills_routes import router as skills_router
from .tasks_routes import router as tasks_router
from .forecast_routes import router as forecast_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Start the task scheduler; release the OpenD sockets on shutdown.

    The moomoo SDK's contexts run non-daemon reader threads, so a process
    that opened one will not exit on its own until they are closed.

    The scheduler stops first, so a run in progress finishes (or reaches its
    next stop check) while the gateway it is using is still open.
    `MARKET_LAB_SCHEDULER=0` serves the API without scheduling anything.
    """
    scheduler = None
    if os.environ.get("MARKET_LAB_SCHEDULER", "1") != "0":
        from market_lab.tasks.scheduler import get_scheduler

        scheduler = get_scheduler()
        scheduler.start()
    yield
    if scheduler is not None:
        scheduler.stop()
    close_options_backtest()
    close_contexts()
    _claude_bridge.close_all()


app = FastAPI(title="market_lab dashboard API", lifespan=lifespan)

# Vite's dev server default origin. Widen this (or make it env-driven) before
# ever deploying this somewhere reachable beyond localhost.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)

app.include_router(portfolio_router)
app.include_router(annotations_router)
app.include_router(cards_router)
app.include_router(screener_router)
app.include_router(skills_router)
app.include_router(moomoo_router)
app.include_router(claude_router)
app.include_router(watchlist_router)
app.include_router(wordcloud_router)
app.include_router(shorts_router)
app.include_router(accumulation_router)
app.include_router(swing_router)
app.include_router(options_router)
app.include_router(options_sim_router)
app.include_router(waves_router)
app.include_router(direction_forecast_router)
app.include_router(options_backtest_router)
app.include_router(templates_router)
app.include_router(backtest_router)
app.include_router(tasks_router)
app.include_router(forecast_router)


@app.get("/api/indicators")
def list_indicators() -> list[dict]:
    return INDICATORS


@app.get("/api/chart")
def chart(
    symbol: str,
    ktype: str = "daily",
    lookback_days: int = 380,
    indicators: str = Query("", description="Comma-separated indicator ids from /api/indicators"),
    session: str = Query(
        "rth",
        description=(
            "'rth' (regular hours, the default) or 'eth' for US extended hours, "
            "04:05-20:00 rather than 09:30-16:00. Intraday only -- extended hours "
            "leave a daily bar unchanged, so asking for it there is refused rather "
            "than silently answered with regular-hours data."
        ),
    ),
    indicator_ktype: str = Query(
        "",
        description=(
            "Candle interval for the RSI/MACD/Volume Delta/CVD sub-charts, if different from "
            "`ktype` -- e.g. main chart at '15min' with indicators computed on 'daily'. "
            "Empty (default) means 'same as ktype'."
        ),
    ),
) -> Response:
    indicator_ids = [i for i in indicators.split(",") if i]
    try:
        fig = build_chart(
            symbol,
            ktype=ktype,
            lookback_days=lookback_days,
            indicator_ids=indicator_ids,
            indicator_ktype=indicator_ktype or None,
            session=session,
        )
    except UnknownIndicatorError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OhlcvTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Plotly's own serializer, not FastAPI's default JSON encoding -- it
    # correctly handles the numpy/pandas/Timestamp values inside a figure
    # spec, which a generic encoder would risk silently mangling.
    return Response(content=pio.to_json(fig), media_type="application/json")

"""Accumulation report for one ticker: price-volume flow, sector relative
strength, and short interest over the same months.

Read from completed daily sessions only (`core.accumulation`), against the
stock's sector index or ETF (`data.benchmarks`). Short interest is ASIC's for
ASX listings -- from the local cache, never fetched inside a page render --
and moomoo's settlement-date series for US listings.

`build` is shared with the Claude brief, so the brief and the panel never
describe the same stock differently.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pandas as pd
from fastapi import APIRouter, HTTPException, Query

from market_lab.core import accumulation
from market_lab.data import benchmarks

from . import chart_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/accumulation", tags=["accumulation"])

LOOKBACK_DAYS = 420     # ~290 sessions: a year of 20-session readings to rank today against
CHART_SESSIONS = 130    # about six months of closes beside the short-interest series


def _bars(symbol: str) -> pd.DataFrame:
    return chart_service._fetch_ohlcv_with_timeout(symbol, "daily", LOOKBACK_DAYS)


def _benchmark_bars(symbol: str, stock_symbol: str) -> pd.DataFrame:
    """Index bars come from yfinance (OpenD does not carry ^AX indices); ETFs through OpenD."""
    if symbol.startswith("^"):
        import pytz

        from market_lab.data.yfinance_source import fetch_ohlcv

        end = date.today() + timedelta(days=1)
        # An ^AX index has no ".AX" suffix, so the fetcher would default it to New York time and
        # move every Sydney-midnight bar onto the previous day; its sessions are Sydney's.
        zone = pytz.timezone("Australia/Sydney") if symbol.startswith("^AX") else None
        frame = fetch_ohlcv(symbol, (end - timedelta(days=LOOKBACK_DAYS)).isoformat(), end.isoformat(), tz=zone)
    else:
        frame = _bars(symbol)
    return accumulation.completed_sessions(frame, stock_symbol)


def _asic_shorts(symbol: str) -> dict:
    from market_lab.data.asic_shorts import short_history

    series = short_history(symbol, days=400)
    if series.empty:
        return {"available": False, "source": "ASIC",
                "detail": "no ASIC history in the local cache for this code -- run the ASIC refresh, "
                          "or nothing has been reported short"}
    return {"available": True, "source": "ASIC", "lag": "published four business days after the position date",
            "points": [{"date": pd.Timestamp(d).strftime("%Y-%m-%d"), "percent": round(float(v), 4)}
                       for d, v in series.items()]}


def _us_shorts(symbol: str) -> dict:
    from market_lab.data import coverage as cov
    from market_lab.data.moomoo_positioning import short_interest

    from . import moomoo_routes
    from .shorts_routes import _gateway_code

    gate = cov.coverage(cov.SHORT_INTEREST, symbol)
    if not gate.covered:
        return {"available": False, "source": "moomoo", "detail": gate.reason}
    try:
        history = short_interest(moomoo_routes._quote(), _gateway_code(symbol), num=24)
    except Exception as exc:
        logger.exception("accumulation: moomoo short interest failed for %s", symbol)
        return {"available": False, "source": "moomoo", "detail": f"gateway unavailable: {exc}"}
    if history.empty:
        return {"available": False, "source": "moomoo",
                "detail": "nothing reported for this symbol -- not the same as none held short"}
    history = history.sort_values("timestamp")
    return {"available": True, "source": "moomoo", "lag": "settlement-date short interest, reported twice a month",
            "points": [{"date": str(row.timestamp_str)[:10], "percent": round(float(row.short_percent), 4)}
                       for row in history.itertuples()]}


def build(symbol: str) -> dict:
    """The report for `symbol`. Raises ValueError when there are too few completed sessions."""
    bars = accumulation.completed_sessions(_bars(symbol), symbol)
    bench = benchmarks.benchmark_for(symbol)
    try:
        bench_bars = _benchmark_bars(bench.symbol, symbol)
    except Exception:
        logger.exception("accumulation: benchmark %s failed for %s", bench.symbol, symbol)
        bench_bars = pd.DataFrame()
    report = accumulation.read(bars, bench_bars if not bench_bars.empty else None)
    shorts = _asic_shorts(symbol) if accumulation.market(symbol) == "AU" else _us_shorts(symbol)
    recent = bars["close"].iloc[-CHART_SESSIONS:]
    return {
        "symbol": symbol,
        "market": accumulation.market(symbol),
        **report,
        "benchmark": {**benchmarks.as_dict(bench), "available": not bench_bars.empty},
        "price": [{"date": pd.Timestamp(d).strftime("%Y-%m-%d"), "close": round(float(c), 4)} for d, c in recent.items()],
        "shorts": shorts,
    }


@router.get("")
def get_accumulation(symbol: str = Query(..., min_length=1)) -> dict:
    symbol = symbol.strip().upper()
    try:
        return build(symbol)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("accumulation failed for %s", symbol)
        raise HTTPException(status_code=502, detail=f"price data unavailable: {exc}") from exc


def brief_lines(symbol: str, report: dict | None = None) -> list[str]:
    """The same report as text, for the Claude brief; pass `report` to reuse one already built."""
    try:
        r = report or build(symbol)
    except Exception:
        logger.exception("research: accumulation failed for %s", symbol)
        return []
    g = r["readings"]

    def show(name, fmt):
        x = g.get(name, {})
        if x.get("value") is None:
            return "n/a"
        pct = f" (p{x['percentile']:.0f} of its past year)" if x.get("percentile") is not None else ""
        return fmt(x["value"]) + pct

    b = r["benchmark"]
    lines = [f"ACCUMULATION (completed session {r['session']}, {r['window']}-session window; percentiles describe, they do not predict)",
             f"- Chaikin money flow {show('cmf', lambda v: f'{v:+.3f}')}; latest close location {show('clv', lambda v: f'{v:+.2f}')}",
             f"- Up/down volume {show('up_down_volume', lambda v: f'{v:.2f}x')}; 5d/20d volume {show('volume_contraction', lambda v: f'{v:.2f}x')}",
             f"- {r['window']}-session return {show('stock_return', lambda v: f'{v:+.1%}')}"]
    if b["available"] and "relative_return" in g:
        label = b["name"] + (" (broad market; sector unknown)" if b["broad"] else "")
        lines.append(f"- vs {label}: {show('benchmark_return', lambda v: f'{v:+.1%}')}, "
                     f"spread {show('relative_return', lambda v: f'{v:+.1%}')}")
    return lines

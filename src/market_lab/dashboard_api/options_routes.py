"""FastAPI routes for the Options page.

Four views, ordered by how often they decide anything rather than by how
much data they move:

1. **Positions** -- the option contracts actually held, priced live with
   their Greeks. The only view about money already at risk.
2. **Volatility** -- one call per underlying: IV, IV rank, IV percentile,
   realised vol and the put/call ratios.
3. **Chain** -- every strike for one expiry.
4. **Unusual activity** -- outsized prints across the market, the one view
   not keyed to a symbol already chosen.

**US (and HK) only**, gated through `data.coverage` like everything else, so
an ASX name gets a plain "no options feed here" rather than an error. Reads
are live rather than cached: option Greeks go stale in seconds and a cached
delta is worse than no delta.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query

from market_lab.data import coverage as cov
from market_lab.data.moomoo_frames import records
from market_lab.portfolio.contracts import STANDARD_OPTION_MULTIPLIER, parse_option_symbol

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/options")


def _quote():
    from . import moomoo_routes

    return moomoo_routes._quote()


def _gate(symbol: str) -> dict | None:
    """The uncovered payload for `symbol`, or None when it is covered."""
    result = cov.coverage(cov.OPTIONS, symbol)
    return None if result.covered else {"symbol": symbol, **result.as_dict()}


# The gateway's way of saying a code does not exist. That is a negative
# answer to a fair question, not a failure -- and it is what every partially
# typed ticker produces, so treating it as an outage means an error banner
# flickering through "N", "NF", "NFL" on the way to "NFLX".
_UNKNOWN_STOCK = "unknown stock"


def _is_unknown_symbol(exc: Exception) -> bool:
    return _UNKNOWN_STOCK in str(exc).lower()


def _fail(what: str, exc: Exception):
    """Report a genuine upstream problem as a 502 naming the cause."""
    logger.exception("%s failed", what)
    raise HTTPException(status_code=502, detail=f"{what} failed: {exc}") from exc


def _not_found(symbol: str) -> dict:
    return {"symbol": symbol, "covered": True, "listed": False,
            "detail": f"the broker does not recognise {symbol}"}


@router.get("/volatility")
def volatility(symbol: str = Query(...)) -> dict:
    """Is volatility expensive on this name, and which way is flow leaning."""
    from market_lab.data.moomoo_options import underlying_overview

    symbol = symbol.strip().upper()
    gated = _gate(symbol)
    if gated:
        return gated

    from .shorts_routes import _gateway_code

    try:
        overview = underlying_overview(_quote(), _gateway_code(symbol))
    except Exception as exc:
        if _is_unknown_symbol(exc):
            return _not_found(symbol)
        _fail("option volatility", exc)

    if not overview:
        return {"symbol": symbol, "covered": True, "listed": False,
                "detail": "no listed options for this symbol"}
    return {"symbol": symbol, "covered": True, "listed": True,
            "earnings": _next_earnings(symbol), **overview}


@router.get("/vol-history")
def vol_history(symbol: str = Query(...), sessions: int = Query(252, ge=21, le=1000)) -> dict:
    """IV against realised, over time, and what that says about premium.

    Refreshes a symbol that is behind the last US session (one or two calls,
    or ~8 on a ticker never fetched), otherwise serves the stored history.
    """
    from market_lab.options.vol_history import load, series, summarize

    symbol = symbol.strip().upper()
    gated = _gate(symbol)
    if gated:
        return gated
    try:
        ctx = _quote()
    except Exception:
        ctx = None
    try:
        frame, note = load(symbol, ctx=ctx)
    except Exception as exc:
        if _is_unknown_symbol(exc):
            return _not_found(symbol)
        _fail("volatility history", exc)
    if frame.empty:
        return {"symbol": symbol, "covered": True, "listed": False,
                "detail": note or "no volatility history -- the symbol may have no listed options"}
    return {"symbol": symbol, "covered": True, "listed": True, "note": note,
            "summary": summarize(frame), "series": series(frame, sessions)}


def _next_earnings(symbol: str) -> dict | None:
    """The next scheduled report, or None.

    Never fatal: a missing earnings date is a smaller loss than the whole
    volatility view, and the calendar is the flakiest of these feeds.
    """
    from moomoo import Market

    from market_lab.data.moomoo_calendars import next_earnings

    from .shorts_routes import _gateway_code

    try:
        return next_earnings(_quote(), Market.US, _gateway_code(symbol))
    except Exception:
        logger.exception("next earnings failed for %s", symbol)
        return None


@router.get("/expirations")
def expirations(symbol: str = Query(...)) -> dict:
    from market_lab.data.moomoo_options import expirations as list_expirations

    symbol = symbol.strip().upper()
    gated = _gate(symbol)
    if gated:
        return gated

    from .shorts_routes import _gateway_code

    try:
        dates = list_expirations(_quote(), _gateway_code(symbol))
    except Exception as exc:
        if _is_unknown_symbol(exc):
            return {**_not_found(symbol), "expirations": []}
        _fail("option expirations", exc)
    return {"symbol": symbol, "covered": True, "expirations": dates}


@router.get("/chain")
def chain(symbol: str = Query(...), expiry: str = Query(...)) -> dict:
    """Every strike for one expiry, with Greeks.

    One expiry at a time on purpose. The gateway would accept a 30-day range,
    but a name like NFLX lists 17 expiries of ~94 contracts and walking them
    all is 1,600 rows nobody reads and a great deal of gateway traffic.
    """
    from market_lab.data.moomoo_options import chain as option_chain

    symbol = symbol.strip().upper()
    gated = _gate(symbol)
    if gated:
        return gated

    from .shorts_routes import _gateway_code

    try:
        frame = option_chain(_quote(), _gateway_code(symbol), expiry)
    except Exception as exc:
        if _is_unknown_symbol(exc):
            return {**_not_found(symbol), "contracts": []}
        _fail("option chain", exc)
    return {"symbol": symbol, "covered": True, "expiry": expiry,
            "contracts": records(frame)}


@router.get("/unusual")
def unusual(count: int = Query(30, ge=1, le=100)) -> dict:
    """Outsized option prints across the US market."""
    from market_lab.data.moomoo_options import unusual_activity

    try:
        frame = unusual_activity(_quote(), count=count)
    except Exception as exc:
        _fail("unusual option activity", exc)
    return {"events": records(frame)}


def _option_holdings() -> list[dict]:
    """Open option positions, straight from the ledger.

    Deliberately **not** `portfolio_service.list_holdings`: that enriches
    every open ticker with a live daily close, so rendering three option rows
    cost fourteen equity price fetches. That tripped a gateway limit nobody
    had measured -- "Get Historical Candlestick request failed due to high
    frequency. Maximum 60 times per 30 seconds" -- and the exception escaped
    as a 500 on a page that had nothing to do with equity prices.

    The ledger has everything this needs (quantity, average cost, total cost)
    in about five milliseconds and no network at all. Market value comes from
    the option snapshot that is fetched anyway, which is both cheaper and
    more correct than a daily close on a contract that moves all session.
    """
    from market_lab.portfolio import ledger
    from market_lab.portfolio.db import PortfolioDB

    trades = PortfolioDB().list_trades(adjusted=True)
    if trades.empty:
        return []

    out = []
    for owner, part in trades.groupby("owner"):
        for pos in ledger.compute_holdings(ledger.group_trades_by_ticker(part)):
            if pos.status != "Open" or not parse_option_symbol(pos.ticker):
                continue
            out.append({
                "ticker": pos.ticker, "owner": str(owner), "shares": pos.shares,
                "avg_cost": pos.avg_cost, "total_cost": pos.total_cost,
            })
    return out


@router.get("/positions")
def positions() -> dict:
    """Held option contracts, priced live.

    **Also checks the contract multiplier the ledger assumes.**
    `portfolio.contracts` documents the standard 100 as an assumption a
    symbol cannot confirm -- mini contracts and contracts adjusted for a
    split carry their own deliverable. The snapshot reports it, so any
    disagreement is surfaced here rather than silently applied: it would move
    every money figure on that position, and a wrong multiplier looks exactly
    like a correct one in a total.
    """
    from market_lab.data.moomoo_options import option_snapshot

    try:
        holdings = _option_holdings()
    except Exception as exc:
        _fail("reading option positions from the ledger", exc)

    if not holdings:
        return {"positions": [], "detail": "no open option positions"}

    by_code = {f"US.{h['ticker']}": h for h in holdings}
    try:
        frame = option_snapshot(_quote(), list(by_code))
    except Exception as exc:
        _fail("option positions", exc)

    out = []
    for row in records(frame):
        holding = by_code.get(row.get("code"))
        if holding is None:
            continue
        contract = parse_option_symbol(holding["ticker"])
        contracts_held = holding["shares"]
        delta = row.get("option_delta")
        theta = row.get("option_theta")
        reported = row.get("option_contract_multiplier")

        out.append({
            **row,
            "ticker": holding["ticker"],
            "owner": holding["owner"],
            "contracts": contracts_held,
            "describes": contract.describe(),
            "avg_cost": holding["avg_cost"],
            "total_cost": holding["total_cost"],
            # Valued at the contract's own live price rather than a daily
            # close: this is an option, it moves all session, and the
            # snapshot is already in hand.
            "market_value": (
                row.get("last_price") * contracts_held * STANDARD_OPTION_MULTIPLIER
                if row.get("last_price") is not None else None
            ),
            # Exposure as if the option were stock: delta x contracts x 100.
            # The number that says how much underlying this position really
            # behaves like, which the premium never shows.
            "delta_exposure": (
                delta * contracts_held * STANDARD_OPTION_MULTIPLIER
                if delta is not None else None
            ),
            "theta_per_day": (
                theta * contracts_held * STANDARD_OPTION_MULTIPLIER
                if theta is not None else None
            ),
            "multiplier_assumed": STANDARD_OPTION_MULTIPLIER,
            "multiplier_reported": reported,
            "multiplier_disagrees": (
                reported is not None and abs(reported - STANDARD_OPTION_MULTIPLIER) > 1e-9
            ),
            **_earnings_against_expiry(contract),
        })
    return {"positions": out}


def _earnings_against_expiry(contract) -> dict:
    """Whether the next report lands before this contract expires.

    The question anyone holding an option through a quarter actually has.
    An option that expires before the report never sees the move it is
    priced partly in anticipation of -- and one that straddles it carries a
    volatility event the Greeks alone do not announce.

    Keyed off the contract's own root, so it works without the page having
    asked about the underlying separately.
    """
    from moomoo import Market

    from market_lab.data.moomoo_calendars import next_earnings

    try:
        found = next_earnings(_quote(), Market.US, f"US.{contract.root}")
    except Exception:
        logger.exception("earnings-vs-expiry failed for %s", contract.root)
        return {}
    if not found:
        return {"earnings": None}

    import datetime as dt

    try:
        when = dt.date.fromisoformat(found["date"])
    except ValueError:
        return {"earnings": found}
    return {
        "earnings": found,
        "earnings_before_expiry": when <= contract.expiry,
    }

"""Routes for the options simulator.

Separate from `options_routes.py`, which is deliberately live-read-only.
Nested under the same `/api/options` prefix so the frontend surface stays
coherent.

`POST /sim/evaluate` is **synchronous**. It is milliseconds of arithmetic
plus at most two gateway calls, so the daemon-thread job machinery that
`backtest_routes` needs for a forty-second grid would be pure ceremony here.

`GET /sim/catalog` ships the strategy templates and the enum values, so the
UI hardcodes none of them -- the same reason `backtest_routes.catalog`
exists.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from market_lab.data import coverage as cov
from market_lab.options.payoff import profile
from market_lab.options.positions import PRICE_BASES, Position, leg_from_chain_row, stock_leg

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/options/sim")

# A position with more legs than this is almost certainly a mistake, and each
# leg costs a chain lookup.
_MAX_LEGS = 8

# Leg patterns, as (right, quantity-sign, strike-order). The UI turns these
# into "pick two strikes" prompts; the maths does not care, but a named
# template is how anyone actually starts.
STRATEGY_TEMPLATES = [
    {"id": "long_call", "name": "Long call", "legs": [{"right": "C", "quantity": 1}]},
    {"id": "long_put", "name": "Long put", "legs": [{"right": "P", "quantity": 1}]},
    {"id": "covered_call", "name": "Covered call",
     "legs": [{"kind": "stock", "quantity": 100}, {"right": "C", "quantity": -1}]},
    {"id": "bull_call_spread", "name": "Bull call spread",
     "legs": [{"right": "C", "quantity": 1}, {"right": "C", "quantity": -1}]},
    {"id": "bear_put_spread", "name": "Bear put spread",
     "legs": [{"right": "P", "quantity": 1}, {"right": "P", "quantity": -1}]},
    {"id": "straddle", "name": "Long straddle",
     "legs": [{"right": "C", "quantity": 1}, {"right": "P", "quantity": 1}]},
    {"id": "strangle", "name": "Long strangle",
     "legs": [{"right": "C", "quantity": 1}, {"right": "P", "quantity": 1}]},
    {"id": "iron_condor", "name": "Iron condor",
     "legs": [{"right": "P", "quantity": 1}, {"right": "P", "quantity": -1},
              {"right": "C", "quantity": -1}, {"right": "C", "quantity": 1}]},
]


class LegRequest(BaseModel):
    code: str | None = None          # an option contract's gateway code
    kind: str = "option"             # "option" | "stock"
    quantity: float
    price: float | None = None       # stock legs only; options price off the chain


class EvaluateRequest(BaseModel):
    symbol: str
    expiry: str
    legs: list[LegRequest] = Field(..., min_length=1, max_length=_MAX_LEGS)
    price_basis: str = "mid"
    # Days from now for the "what is it worth before expiry" curve. Defaults
    # to halfway to expiry, which is where the difference between the two
    # curves is most visible.
    target_days: int | None = None
    # Move every leg's implied vol by this many points, so the assumption can
    # be poked rather than merely disclosed.
    iv_shift: float = 0.0


def _quote():
    from . import moomoo_routes

    return moomoo_routes._quote()


@router.get("/catalog")
def catalog() -> dict:
    """What the builder may offer, so the UI invents nothing."""
    return {
        "strategies": STRATEGY_TEMPLATES,
        "price_bases": list(PRICE_BASES),
        "max_legs": _MAX_LEGS,
        "notes": {
            "price_basis": (
                "mid values the position; natural is what opening it would "
                "actually cost, crossing the spread on every leg"
            ),
            "model": (
                "payoff at expiry is intrinsic value minus what you paid -- "
                "exact arithmetic, no pricing model, no volatility assumption"
            ),
        },
    }


@router.post("/evaluate")
def evaluate(req: EvaluateRequest) -> dict:
    """The payoff profile for a position built from real chain rows."""
    from market_lab.data.moomoo_options import chain

    symbol = req.symbol.strip().upper()
    gate = cov.coverage(cov.OPTIONS, symbol)
    if not gate.covered:
        return {"symbol": symbol, **gate.as_dict()}

    if req.price_basis not in PRICE_BASES:
        raise HTTPException(status_code=400,
                            detail=f"price_basis must be one of {list(PRICE_BASES)}")

    from .options_routes import _is_unknown_symbol, _not_found
    from .shorts_routes import _gateway_code

    ctx = _quote()
    try:
        rows = chain(ctx, _gateway_code(symbol), req.expiry)
        spot_frame = ctx.get_market_snapshot([_gateway_code(symbol)])[1]
    except Exception as exc:
        if _is_unknown_symbol(exc):
            return _not_found(symbol)
        logger.exception("option chain for the simulator failed")
        raise HTTPException(status_code=502, detail=f"chain unavailable: {exc}") from exc

    if rows is None or rows.empty:
        return {"symbol": symbol, "covered": True, "listed": False,
                "detail": f"no contracts listed for {symbol} expiring {req.expiry}"}

    by_code = {str(r["code"]): r for r in rows.to_dict("records")}
    spot = float(spot_frame.iloc[0]["last_price"]) if len(spot_frame) else None

    legs = []
    for item in req.legs:
        if item.kind == "stock":
            if spot is None and item.price is None:
                raise HTTPException(status_code=400,
                                    detail="a stock leg needs a price when spot is unavailable")
            legs.append(stock_leg(symbol, quantity=item.quantity,
                                  price=item.price if item.price is not None else spot))
            continue
        row = by_code.get(item.code or "")
        if row is None:
            raise HTTPException(
                status_code=400,
                detail=f"{item.code} is not in {symbol}'s {req.expiry} chain",
            )
        try:
            legs.append(leg_from_chain_row(row, quantity=item.quantity,
                                           price_basis=req.price_basis))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    position = Position(symbol=symbol, legs=legs, spot=spot)
    try:
        result = profile(position)
    except ValueError as exc:
        # A refusal with a reason -- e.g. a position spanning two expiries.
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Value before expiry, and what the market's pricing implies about the
    # outcome. Both need a model, unlike everything above them.
    import datetime as dt

    from market_lab.options.market import default_assumptions
    from market_lab.options.payoff import value_at
    from market_lab.options.probability import outlook
    from market_lab.options.pricing import years_to

    expiry_date = dt.date.fromisoformat(req.expiry)
    days_left = max((expiry_date - dt.date.today()).days, 0)
    target_days = req.target_days if req.target_days is not None else days_left // 2
    target_days = min(max(target_days, 0), days_left)

    assumptions = default_assumptions(iv_shift=req.iv_shift / 100.0)
    t_to_expiry = years_to(expiry_date)
    t_remaining = max(days_left - target_days, 0) / 365.0

    target_curve = value_at(
        position, result.prices, t=t_remaining,
        r=assumptions.rate, q=assumptions.dividend_yield,
        iv_shift=assumptions.iv_shift,
    ) if t_remaining > 0 else None

    warnings = list(result.warnings)
    if target_curve is None and t_remaining > 0:
        warnings.append(
            "no value-before-expiry curve: a leg has no usable implied "
            "volatility, and borrowing the chain's average for the one "
            "contract nobody will quote would invent a price. The expiry "
            "curve above is unaffected -- it needs no volatility at all"
        )

    chances = None
    scenario_vol = next((leg.iv for leg in position.legs if leg.iv), None)
    if scenario_vol and spot and t_to_expiry > 0:
        alternatives = _alternative_vols(symbol)
        view = outlook(
            position, spot=spot, sigma=scenario_vol + assumptions.iv_shift,
            t=t_to_expiry, r=assumptions.rate, q=assumptions.dividend_yield,
            sigma_source="the nearest leg's own implied vol",
            alternatives=alternatives,
        )
        chances = {
            "chance_of_profit": view.chance_of_profit,
            "expected_pnl": view.expected_pnl,
            "sigma": view.sigma,
            "sigma_source": view.sigma_source,
            "measure": view.measure,
            # Reported with the spread, because the answer moves a lot with
            # the vol chosen and one figure to two decimals hides that.
            "alternatives": view.alternatives,
        }

    return {
        "symbol": symbol,
        "covered": True,
        "listed": True,
        "target_days": target_days,
        "target_pnl": target_curve,
        "outlook": chances,
        "spot": result.spot,
        "expiry": result.expiry,
        "net_cost": result.net_cost,
        "prices": result.prices,
        "expiry_pnl": result.expiry_pnl,
        "breakevens": result.breakevens,
        "max_gain": result.max_gain,
        "max_loss": result.max_loss,
        "unbounded_up": result.unbounded_up,
        "unbounded_down": result.unbounded_down,
        "greeks": result.greeks,
        "legs": [
            {"code": leg.code, "describes": leg.describe(), "quantity": leg.quantity,
             "price": leg.price, "price_basis": leg.price_basis, "cost": leg.cost,
             "bid": leg.bid, "ask": leg.ask, "iv": leg.iv, "delta": leg.delta}
            for leg in position.legs
        ],
        "warnings": warnings,
        # Stated on every response and rendered as a strip, not a tooltip:
        # the expiry curve is exact arithmetic, and everything else here
        # rests on choices that move the answer.
        "assumptions": {
            "price_basis": req.price_basis,
            "expiry_curve": "exact arithmetic -- no model, no volatility",
            **assumptions.as_dict(),
        },
    }


def _alternative_vols(symbol: str) -> dict[str, float]:
    """Other defensible volatilities for the same underlying.

    Implied, 30-day realised and one-year realised routinely disagree by ten
    points on the same name, which can move a chance of profit by fifteen.
    All three already arrive in one call, so showing the spread costs
    nothing and quoting a single number would hide it.
    """
    from market_lab.data.moomoo_options import underlying_overview

    from .shorts_routes import _gateway_code

    try:
        overview = underlying_overview(_quote(), _gateway_code(symbol))
    except Exception:
        logger.exception("alternative vols unavailable for %s", symbol)
        return {}

    out = {}
    for label, key in (("chain implied", "iv"), ("realised 30d", "hv_30d"),
                       ("realised 1y", "hv_365d")):
        value = overview.get(key)
        if value:
            out[label] = float(value) / 100.0
    return out


@router.get("/marks/status")
def marks_status() -> dict:
    """What the chain archive holds, and whether it has stopped being fed.

    Reported rather than left to be noticed. A silent stop is this archive's
    worst failure: nothing breaks, no error appears, and the gap is only
    discovered when someone goes looking for a history that was never
    recorded -- by which time it cannot be recovered.

    The gap list distinguishes the two ways that happens. A day nobody ran is
    indistinguishable from a market holiday without a trading calendar, which
    this repo does not have. A symbol missing on a day other symbols *were*
    recorded is unambiguous, and is the quieter failure -- the row count keeps
    rising and one ticker stops having a history.
    """
    from market_lab.options.marks_db import OptionMarksDB

    try:
        db = OptionMarksDB()
        status, gaps = db.status(), db.gaps()
    except Exception as exc:
        logger.exception("option marks status failed")
        raise HTTPException(status_code=502, detail=f"archive unreadable: {exc}") from exc

    dropped = [g for g in gaps if g.definite]
    return {
        "rows": status.rows,
        "symbols": status.symbols,
        "first_day": status.first_day,
        "last_day": status.last_day,
        "days_since_last": status.days_since_last,
        "stale": status.stale,
        "gaps": [
            {"first": g.first, "last": g.last, "weekdays": g.weekdays,
             "definite": g.definite, "symbol": g.symbol}
            for g in gaps
        ],
        "dropped_symbols": sorted({g.symbol for g in dropped if g.symbol}),
        "detail": (
            "no marks recorded yet -- run scripts/refresh_option_marks.py"
            if status.rows == 0 else
            f"last archived {status.last_day}"
            + (f", {status.days_since_last} days ago" if status.days_since_last else "")
        ),
    }


# --------------------------------------------------------- the refresh job
# One at a time, process-wide. The run is a few dozen paced gateway calls
# against a shared rate limit; a second concurrent run would only make both
# slower and risk the limiter refusing on behalf of the charts too. Same
# daemon-thread shape as `screener_routes` -- FastAPI's BackgroundTasks runs
# inside the worker after the response, which would hold a request worker for
# the whole download.
_refresh_lock = threading.Lock()
_refresh: dict[str, Any] = {"status": "idle"}
# Kept so a caller can wait for the run deterministically instead of polling
# against a clock. The tests need that: a two-second poll budget passed alone
# and failed once inside the full suite, and the cause was never pinned down
# -- most likely just thread scheduling under load. Any budget picked to
# survive that is also wide enough to hide a real hang, so the timing
# dependence is removed rather than tuned.
_refresh_thread: threading.Thread | None = None


class RefreshRequest(BaseModel):
    """Mirrors the flags on `scripts/refresh_option_marks.py`."""

    symbols: list[str] | None = Field(None, max_length=25)
    expiries: int | None = Field(None, ge=1, le=12)


def _run_refresh(body: RefreshRequest) -> None:
    from market_lab.options.archive import refresh
    from market_lab.options.marks_db import OptionMarksDB, export_parquet

    started = time.time()
    try:
        db = OptionMarksDB()
        result = refresh(body.symbols, body.expiries, db=db)
        # Exported in the same breath as the fetch, deliberately. The whole
        # failure mode of this archive is someone forgetting to run something;
        # a separate export step to remember would recreate it exactly. It
        # rewrites only the current month, so it costs milliseconds.
        exported = [p.name for p in export_parquet(db)]
        _refresh.update(
            status="done", elapsed=round(time.time() - started, 1),
            exported=exported, **result.as_dict(),
        )
    except Exception as exc:   # a failed download must not kill the API process
        logger.exception("option marks refresh failed")
        _refresh.update(
            status="failed", error=f"{type(exc).__name__}: {exc}"[:400],
            elapsed=round(time.time() - started, 1),
        )


@router.post("/marks/refresh")
def start_refresh(body: RefreshRequest) -> dict:
    """Download today's chains and archive them. 409 if one is already going.

    **The one write path in this package that touches the gateway**, and the
    only reason it is exposed to a browser at all: the archive's value is a
    function of calendar time, so the cost of a missed day is permanent and
    the cost of a redundant click is nil -- the day's rows are keyed
    `(code, as_of)` and simply overwrite.
    """
    with _refresh_lock:
        if _refresh.get("status") == "running":
            raise HTTPException(status_code=409, detail="An archive refresh is already running.")
        global _refresh_thread
        _refresh.clear()
        _refresh.update(status="running", params=body.model_dump())
        _refresh_thread = threading.Thread(target=_run_refresh, args=(body,), daemon=True)
        _refresh_thread.start()
    return dict(_refresh)


@router.get("/marks/refresh")
def refresh_job() -> dict:
    """Current or most recent refresh. `status` is idle, running, done or
    failed; `notes` carries whatever half-worked."""
    return dict(_refresh)


# ------------------------------------------------------------ paper trading
class OpenPaperRequest(BaseModel):
    name: str
    symbol: str
    expiry: str
    legs: list[LegRequest] = Field(..., min_length=1, max_length=_MAX_LEGS)
    price_basis: str = "mid"
    note: str | None = None


def _paper_db():
    from market_lab.options.paper_db import PaperDB

    return PaperDB()


def _marks_db():
    from market_lab.options.marks_db import OptionMarksDB

    return OptionMarksDB()


@router.post("/paper")
def open_paper(req: OpenPaperRequest) -> dict:
    """Record a hypothetical position at today's real prices.

    Validated against a live chain so the legs are contracts that exist at
    prices someone was quoting -- a position recorded from typed numbers
    would be evidence of nothing later.
    """
    evaluated = evaluate(EvaluateRequest(
        symbol=req.symbol, expiry=req.expiry, legs=req.legs,
        price_basis=req.price_basis,
    ))
    if not evaluated.get("listed"):
        return evaluated

    from market_lab.options.market import FITTED_RATE

    db = _paper_db()
    position_id = db.open_position(
        name=req.name.strip() or f"{req.symbol} {req.expiry}",
        symbol=req.symbol.strip().upper(),
        legs=[
            {"kind": "option", "code": leg["code"], "quantity": leg["quantity"],
             "multiplier": 100, "price": leg["price"],
             "price_basis": leg["price_basis"], "iv": leg["iv"]}
            for leg in evaluated["legs"]
        ],
        net_cost=evaluated["net_cost"],
        spot=evaluated.get("spot"),
        rate=FITTED_RATE,
        rate_source="fitted to the broker's own Greeks",
        note=req.note,
    )
    return {"id": position_id, **(db.position(position_id) or {})}


@router.get("/paper")
def list_paper(status: str | None = None) -> dict:
    """Open positions with their history.

    **Cache-only: this never calls the gateway.** Marks come from the
    archive, which is what makes a page load free -- the lesson
    `_option_holdings` learned when rendering three rows fetched fourteen
    live quotes and tripped a rate limit.
    """
    from market_lab.options.paper_db import mark_history

    db, marks = _paper_db(), _marks_db()
    positions = db.positions(status=status)

    out = []
    for position in positions:
        history = mark_history(position, marks)
        latest = history[-1] if history else None
        out.append({
            **position,
            "marks": [
                {"as_of": m.as_of, "value": m.value, "pnl": m.pnl,
                 "spot": m.underlying_spot, "complete": m.complete}
                for m in history
            ],
            "value": latest.value if latest else None,
            "pnl": latest.pnl if latest else None,
            "marked_to": latest.as_of if latest else None,
            "incomplete_mark": bool(latest and not latest.complete),
        })

    archive = marks.status()
    return {
        "positions": out,
        # Surfaced with the positions, because a stale archive means every
        # P&L above is stale too and nothing else on the page would say so.
        "archive": {
            "last_day": archive.last_day,
            "days_since_last": archive.days_since_last,
            "stale": archive.stale,
        },
    }


@router.post("/paper/{position_id}/close")
def close_paper(position_id: int) -> dict:
    if not _paper_db().close_position(position_id):
        raise HTTPException(status_code=404, detail="no open position with that id")
    return {"id": position_id, "status": "closed"}


@router.delete("/paper/{position_id}")
def delete_paper(position_id: int) -> dict:
    """Remove a hypothetical.

    Allowed, unlike a real trade: a hypothesis may be abandoned. The archive
    is untouched -- those marks belong to the market and other positions may
    hold the same contracts.
    """
    if not _paper_db().delete_position(position_id):
        raise HTTPException(status_code=404, detail="no position with that id")
    return {"id": position_id, "deleted": True}

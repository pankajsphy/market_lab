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

    return {
        "symbol": symbol,
        "covered": True,
        "listed": True,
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
        "warnings": result.warnings,
        # Stated on every response, because the absence of a model is the most
        # important thing about this number.
        "assumptions": {
            "model": "none -- payoff at expiry is exact arithmetic",
            "price_basis": req.price_basis,
            "note": (
                "this is value at expiry only; what the position is worth "
                "before then needs a pricing model and is not shown yet"
            ),
        },
    }


@router.get("/marks/status")
def marks_status() -> dict:
    """What the chain archive holds, and whether it has stopped being fed.

    Reported rather than left to be noticed. A silent stop is this archive's
    worst failure: nothing breaks, no error appears, and the gap is only
    discovered when someone goes looking for a history that was never
    recorded -- by which time it cannot be recovered.
    """
    from market_lab.options.marks_db import OptionMarksDB

    try:
        status = OptionMarksDB().status()
    except Exception as exc:
        logger.exception("option marks status failed")
        raise HTTPException(status_code=502, detail=f"archive unreadable: {exc}") from exc

    return {
        "rows": status.rows,
        "symbols": status.symbols,
        "first_day": status.first_day,
        "last_day": status.last_day,
        "days_since_last": status.days_since_last,
        "stale": status.stale,
        "detail": (
            "no marks recorded yet -- run scripts/refresh_option_marks.py"
            if status.rows == 0 else
            f"last archived {status.last_day}"
            + (f", {status.days_since_last} days ago" if status.days_since_last else "")
        ),
    }

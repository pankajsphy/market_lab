"""FastAPI routes for the Portfolio tab -- thin HTTP layer over
`portfolio_service.py`. Mirrors `app.py`'s existing style: routes parse/
validate input, delegate to a service function, and translate known
exceptions to HTTP status codes; no business logic lives here.
"""

from __future__ import annotations

from typing import Optional

import plotly.io as pio
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from market_lab.portfolio.db import CASH_OWNERS, DEFAULT_CASH_OWNER, PortfolioDB
from market_lab.portfolio.ledger import OversellError

from . import portfolio_service as service
from .portfolio_service import TransactionNotFoundError

router = APIRouter(prefix="/api/portfolio")

# One shared instance, matching `PortfolioDB`'s own default-path
# auto-creation on first use -- there's no per-request state to isolate,
# and every route needs the same on-disk database.
_db = PortfolioDB()


class TransactionIn(BaseModel):
    ticker: str
    side: str
    trade_date: str
    shares: float
    price: float
    commission: float = 0.0
    note: Optional[str] = None


class TransactionUpdate(BaseModel):
    ticker: Optional[str] = None
    side: Optional[str] = None
    trade_date: Optional[str] = None
    shares: Optional[float] = None
    price: Optional[float] = None
    commission: Optional[float] = None
    note: Optional[str] = None


class DividendIn(BaseModel):
    ticker: str
    pay_date: str
    amount: float
    note: Optional[str] = None


class DividendUpdate(BaseModel):
    ticker: Optional[str] = None
    pay_date: Optional[str] = None
    amount: Optional[float] = None
    note: Optional[str] = None


class CashIn(BaseModel):
    type: str
    txn_date: str
    amount: float
    note: Optional[str] = None
    owner: str = DEFAULT_CASH_OWNER


class CashUpdate(BaseModel):
    type: Optional[str] = None
    txn_date: Optional[str] = None
    amount: Optional[float] = None
    note: Optional[str] = None
    owner: Optional[str] = None


def _fields(model: BaseModel) -> dict:
    return model.model_dump(exclude_unset=True)


# ------------------------------------------------------------- read routes
@router.get("/holdings")
def get_holdings() -> list[dict]:
    return service.list_holdings(_db)


@router.get("/summary")
def get_summary() -> dict:
    return service.get_summary(_db)


@router.get("/performance")
def get_performance(
    range: str = Query("1M", description="1D|5D|1M|6M|YTD|1Y|All -- ignored if start/end are given"),  # noqa: A002
    start: Optional[str] = Query(None, description="ISO date; requires `end` too (Custom range)"),
    end: Optional[str] = Query(None, description="ISO date; requires `start` too (Custom range)"),
) -> Response:
    try:
        fig = service.get_performance_figure(_db, range_key=range, start=start, end=end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=pio.to_json(fig), media_type="application/json")


# ---------------------------------------------------------- transactions
@router.get("/transactions")
def get_transactions(ticker: Optional[str] = None) -> list[dict]:
    return service.list_transactions(_db, ticker=ticker)


@router.post("/transactions")
def post_transaction(body: TransactionIn) -> dict:
    try:
        trade_id = service.add_transaction(_db, **body.model_dump())
    except (ValueError, OversellError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": trade_id}


@router.put("/transactions/{trade_id}")
def put_transaction(trade_id: int, body: TransactionUpdate) -> dict:
    try:
        service.update_transaction(_db, trade_id, **_fields(body))
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OversellError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/transactions/{trade_id}")
def delete_transaction(trade_id: int) -> dict:
    try:
        service.delete_transaction(_db, trade_id)
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OversellError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


# ------------------------------------------------------------- dividends
@router.get("/dividends")
def get_dividends(ticker: Optional[str] = None) -> list[dict]:
    return service.list_dividends(_db, ticker=ticker)


@router.post("/dividends")
def post_dividend(body: DividendIn) -> dict:
    try:
        dividend_id = service.add_dividend(_db, **body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": dividend_id}


@router.put("/dividends/{dividend_id}")
def put_dividend(dividend_id: int, body: DividendUpdate) -> dict:
    try:
        service.update_dividend(_db, dividend_id, **_fields(body))
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/dividends/{dividend_id}")
def delete_dividend(dividend_id: int) -> dict:
    try:
        service.delete_dividend(_db, dividend_id)
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


# ------------------------------------------------------------------ cash
@router.get("/cash/owners")
def get_cash_owners() -> list[str]:
    """Whose cash the ledger tracks -- the dashboard renders one panel per
    entry, so this keeps the panels and the accepted values in step."""
    return list(CASH_OWNERS)


@router.get("/cash")
def get_cash() -> list[dict]:
    return service.list_cash(_db)


@router.post("/cash")
def post_cash(body: CashIn) -> dict:
    try:
        cash_id = service.add_cash(_db, **body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": cash_id}


@router.put("/cash/{cash_id}")
def put_cash(cash_id: int, body: CashUpdate) -> dict:
    try:
        service.update_cash(_db, cash_id, **_fields(body))
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/cash/{cash_id}")
def delete_cash(cash_id: int) -> dict:
    try:
        service.delete_cash(_db, cash_id)
    except TransactionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}

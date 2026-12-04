"""FastAPI routes for the Portfolio tab -- thin HTTP layer over
`portfolio_service.py`. Mirrors `app.py`'s existing style: routes parse/
validate input, delegate to a service function, and translate known
exceptions to HTTP status codes; no business logic lives here.
"""

from __future__ import annotations

import datetime as dt
from typing import Optional

import plotly.io as pio
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from market_lab.portfolio.db import (
    CASH_OWNERS, DEFAULT_CASH_OWNER, DEFAULT_OWNER, OWNERS, RECONCILABLE_BROKER, PortfolioDB,
)
import logging
from market_lab.portfolio.ledger import OversellError

from . import portfolio_service as service
from .portfolio_service import TransactionNotFoundError

logger = logging.getLogger(__name__)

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
    owner: str = DEFAULT_OWNER
    broker: str = ""


class TransactionUpdate(BaseModel):
    ticker: Optional[str] = None
    side: Optional[str] = None
    trade_date: Optional[str] = None
    shares: Optional[float] = None
    price: Optional[float] = None
    commission: Optional[float] = None
    note: Optional[str] = None
    owner: Optional[str] = None
    broker: Optional[str] = None


class DividendIn(BaseModel):
    ticker: str
    pay_date: str
    amount: float
    note: Optional[str] = None
    owner: str = DEFAULT_OWNER


class DividendUpdate(BaseModel):
    ticker: Optional[str] = None
    pay_date: Optional[str] = None
    amount: Optional[float] = None
    note: Optional[str] = None
    owner: Optional[str] = None


class CashIn(BaseModel):
    type: str
    txn_date: str
    amount: float
    note: Optional[str] = None
    owner: str = DEFAULT_CASH_OWNER


class ImportRow(BaseModel):
    """One fill to copy from the broker into the ledger."""

    ticker: str
    trade_date: str
    side: str
    shares: float
    price: float
    # Not defaulted from anything. The broker's deal rows carry no fee, so a
    # commission here would be invented -- a visible zero the user corrects
    # beats a plausible number they never think to check.
    commission: float = 0.0
    note: Optional[str] = None


class ImportRequest(BaseModel):
    owner: str = DEFAULT_OWNER
    rows: list[ImportRow]


class CashUpdate(BaseModel):
    type: Optional[str] = None
    txn_date: Optional[str] = None
    amount: Optional[float] = None
    note: Optional[str] = None
    owner: Optional[str] = None


def _fields(model: BaseModel) -> dict:
    return model.model_dump(exclude_unset=True)


# ------------------------------------------------------------- read routes
@router.get("/owners")
def get_owners() -> list[str]:
    """Everyone the ledger can attribute a row to.

    The dashboard renders one panel per name, so this is the closed set that
    keeps a typo from creating a phantom third person.
    """
    return list(OWNERS)


@router.get("/holdings")
def get_holdings(owner: Optional[str] = None) -> list[dict]:
    return service.list_holdings(_db, owner=owner)


@router.get("/summary")
def get_summary(owner: Optional[str] = None) -> dict:
    return service.get_summary(_db, owner=owner)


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
def get_transactions(ticker: Optional[str] = None, owner: Optional[str] = None) -> list[dict]:
    return service.list_transactions(_db, ticker=ticker, owner=owner)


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
def get_dividends(ticker: Optional[str] = None, owner: Optional[str] = None) -> list[dict]:
    return service.list_dividends(_db, ticker=ticker, owner=owner)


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


# ---------------------------------------------------------------- splits
class SplitIn(BaseModel):
    ticker: str
    ex_date: str
    # New shares per old share: 0.2 for a 1-for-5 consolidation, 2 for a 2-for-1 split.
    ratio: float
    note: Optional[str] = None


@router.get("/splits")
def get_splits(ticker: Optional[str] = None) -> list[dict]:
    """Splits and consolidations the ledger restates earlier trades by."""
    return _db.list_splits(ticker=ticker).to_dict(orient="records")


@router.post("/splits")
def post_split(body: SplitIn) -> dict:
    from market_lab.portfolio.splits import describe

    try:
        dt.date.fromisoformat(body.ex_date)
        split_id = _db.upsert_split(ticker=body.ticker, ex_date=body.ex_date, ratio=body.ratio,
                                    source="manual", note=body.note or describe(body.ratio))
        # A split that leaves a later sell short of shares is a wrong ratio or date.
        service.replay_each_owner(_db.list_trades(adjusted=True))
    except OversellError as exc:
        _db.delete_split(split_id)
        raise HTTPException(status_code=400, detail=f"that split would leave a later sale short: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": split_id}


@router.delete("/splits/{split_id}")
def delete_split(split_id: int) -> dict:
    if not _db.delete_split(split_id):
        raise HTTPException(status_code=404, detail="no such split")
    return {"ok": True}


@router.post("/splits/sync")
def sync_splits() -> dict:
    """Look up every traded ticker's split history on yfinance now and record what is missing."""
    from market_lab.portfolio.splits import sync_from_yfinance

    return {"added": sync_from_yfinance(_db)}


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


# ------------------------------------------------------- reconciliation
def _broker_symbol(code: str) -> str:
    """OpenD's `AU.4DX` / `US.AAPL` in the ledger's own vocabulary.

    The ledger writes ASX names with a `.AX` suffix (yfinance's convention,
    which the rest of this app uses) and US names bare.
    """
    market, _, symbol = code.partition(".")
    return f"{symbol}.AX" if market == "AU" else symbol


@router.get("/reconcile")
def reconcile(
    owner: str = Query(DEFAULT_OWNER, description="Whose ledger and whose OpenD"),
    start: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to 90 days back"),
    end: Optional[str] = Query(None, description="YYYY-MM-DD; defaults to today"),
) -> dict:
    """The ledger against the broker, for one owner.

    **Grouped by (ticker, date, side) before comparing, never row to row.**
    The broker records every partial fill -- one KCN sell came back as 202,
    193 and 5 on the same day -- while the ledger holds one line per order.
    Matching rows one-to-one scores those as three broker rows the ledger is
    missing plus one ledger row the broker never saw, which is four false
    discrepancies from a trade that reconciles perfectly.

    The owner filter is what makes this meaningful at all: OpenD logs in as
    one person, so comparing a household ledger against it would report the
    other person's entire trading history as missing.
    """
    from . import moomoo_routes

    deals = moomoo_routes.deals(start=start, end=end, code="", owner=owner)

    broker: dict[tuple, dict] = {}
    for row in deals["deals"]:
        key = (_broker_symbol(str(row["code"])), str(row["create_time"])[:10], str(row["trd_side"]))
        agg = broker.setdefault(key, {"shares": 0.0, "consideration": 0.0, "fills": 0})
        qty = float(row["qty"])
        agg["shares"] += qty
        agg["consideration"] += qty * float(row["price"])
        agg["fills"] += 1

    ledger_rows = _db.list_trades(owner=owner)
    window = (deals["requested"]["start"], deals["requested"]["end"])
    mine: dict[tuple, dict] = {}
    # Trades executed somewhere OpenD cannot see -- CMC and the like. They can
    # never match a moomoo fill, so counting them as discrepancies would leave
    # a permanent block of false "missing" rows that hides the real ones. A
    # blank broker is *not* excluded: that means unrecorded, not "elsewhere".
    elsewhere: list[dict] = []
    for row in ledger_rows.itertuples():
        if not (window[0] <= row.trade_date <= window[1]):
            continue
        if row.broker and row.broker != RECONCILABLE_BROKER:
            elsewhere.append({
                "ticker": row.ticker, "date": row.trade_date, "side": row.side,
                "shares": float(row.shares), "broker": row.broker,
            })
            continue
        key = (row.ticker, row.trade_date, row.side)
        agg = mine.setdefault(key, {"shares": 0.0, "consideration": 0.0, "rows": 0})
        agg["shares"] += float(row.shares)
        agg["consideration"] += float(row.shares) * float(row.price)
        agg["rows"] += 1

    # A ledger row for the same ticker, side and quantity within a few days.
    # This ledger consolidates and date-shifts entries -- one ACDC buy sits on
    # 07-07 against the broker's 07-06 -- so a "missing" fill is often already
    # recorded under a neighbouring date. Importing it would silently double
    # the position, which is the one way this feature can do real damage.
    by_shape: dict = {}
    for row in ledger_rows.itertuples():
        by_shape.setdefault((row.ticker, row.side, round(float(row.shares), 6)), []).append(
            row.trade_date
        )

    def _near_duplicate(ticker, date, side, shares) -> str | None:
        if shares is None:
            return None
        candidates = by_shape.get((ticker, side, round(float(shares), 6)), [])
        for other in candidates:
            try:
                gap = abs((dt.date.fromisoformat(other) - dt.date.fromisoformat(date)).days)
            except ValueError:
                continue
            if gap <= 3:
                return other
        return None

    def _entry(key, led, brk) -> dict:
        ticker, date, side = key

        # The part of a partly-recorded day the ledger is still missing.
        #
        # An import run mid-session captures the fills that had happened by
        # then; anything filled afterwards lands on a date the ledger already
        # has a row for, so it is `differing` rather than `broker_only` --
        # and before this was carried, a differing day could only be *counted*
        # on screen, never imported. Shivani's 4DX.AX sat 635 shares short
        # that way: imported 12:37, a second order filled 15:54.
        #
        # Priced by the leftover consideration rather than the day's VWAP, so
        # importing the remainder leaves the day's total cost exactly equal to
        # what the broker charged even when the two orders filled at different
        # prices.
        remainder_shares = remainder_price = None
        if led and brk:
            gap = brk["shares"] - led["shares"]
            if gap > 1e-6:
                remainder_shares = round(gap, 6)
                remainder_price = (brk["consideration"] - led["consideration"]) / gap

        # A ledger heavier than the broker is the opposite problem -- a
        # double entry or a wrong quantity -- and importing cannot fix it, so
        # no remainder is offered and the row stays visible as a difference.
        return {
            "ticker": ticker, "date": date, "side": side,
            "uncovered_shares": None,
            "remainder_shares": remainder_shares,
            "remainder_price": remainder_price,
            "possible_duplicate_of": (
                _near_duplicate(ticker, date, side, brk["shares"] if not led else remainder_shares)
                if brk and (not led or remainder_shares)
                else None
            ),
            "ledger_shares": led["shares"] if led else None,
            "broker_shares": brk["shares"] if brk else None,
            "ledger_avg_price": (led["consideration"] / led["shares"]) if led and led["shares"] else None,
            "broker_avg_price": (brk["consideration"] / brk["shares"]) if brk and brk["shares"] else None,
            "broker_fills": brk["fills"] if brk else 0,
        }

    # What the ledger already holds per ticker, so an unpaired sell can be
    # spotted before it is imported rather than after. Brokers hand out
    # promotional shares, which arrive as a position with no purchase behind
    # them -- importing the eventual sale on its own then strands it, and the
    # user meets a raw oversell error instead of the real explanation.
    held: dict = {}
    for row in ledger_rows.itertuples():
        held[row.ticker] = held.get(row.ticker, 0.0) + (
            float(row.shares) if row.side == "BUY" else -float(row.shares)
        )

    agreed, differing, ledger_only, broker_only = [], [], [], []
    for key in sorted(set(mine) | set(broker)):
        led, brk = mine.get(key), broker.get(key)
        entry = _entry(key, led, brk)
        if led and brk:
            (agreed if abs(led["shares"] - brk["shares"]) < 1e-6 else differing).append(entry)
        elif led:
            ledger_only.append(entry)
        else:
            if entry["side"] == "SELL":
                shortfall = (entry["broker_shares"] or 0.0) - held.get(entry["ticker"], 0.0)
                if shortfall > 1e-9:
                    entry["uncovered_shares"] = round(shortfall, 6)
            broker_only.append(entry)

    return {
        "owner": owner,
        "window": {"start": window[0], "end": window[1]},
        "broker_earliest_fill": deals["returned"]["start"],
        "broker_note": deals["note"],
        "counts": {
            "agreed": len(agreed), "differing": len(differing),
            "ledger_only": len(ledger_only), "broker_only": len(broker_only),
            "other_broker": len(elsewhere),
        },
        "agreed": agreed,
        "differing": differing,
        "ledger_only": ledger_only,
        "broker_only": broker_only,
        # Set aside rather than judged -- see the loop above.
        "other_broker": elsewhere,
    }


@router.post("/import")
def import_from_broker(body: ImportRequest) -> dict:
    """Copy chosen broker fills into the ledger, as one all-or-nothing batch.

    Takes the rows explicitly rather than re-deriving them from
    `/reconcile`: the user ticked what they saw, and re-running the
    comparison here could import something they never looked at if the feed
    moved in between.

    **Written together, validated once, rolled back entirely on failure.**
    Row-by-row validation cannot work: a buy and the sell it funds are often
    imported in the same batch, so every intermediate state is inconsistent
    by construction, and validating each in turn rejects work that is
    correct as a whole. Anything already written is undone if the final
    replay fails, so a rejected import leaves the ledger exactly as it was.
    """
    if body.owner not in OWNERS:
        raise HTTPException(status_code=400, detail=f"owner must be one of {OWNERS}")
    if not body.rows:
        return {"imported": 0, "ids": []}

    written: list[int] = []
    try:
        for row in body.rows:
            written.append(
                _db.insert_trade(
                    ticker=row.ticker, side=row.side, trade_date=row.trade_date,
                    shares=row.shares, price=row.price, commission=row.commission,
                    note=row.note or "imported from broker fills",
                    owner=body.owner, broker=RECONCILABLE_BROKER,
                )
            )
        service.replay_each_owner(_db.list_trades(adjusted=True))
    except Exception as exc:
        for trade_id in written:
            try:
                _db.delete_trade(trade_id)
            except Exception:
                logger.exception("import rollback failed for trade %s", trade_id)
        detail = str(exc)
        status = 400 if isinstance(exc, (ValueError, OversellError)) else 500
        raise HTTPException(status_code=status, detail=f"import rejected, nothing written: {detail}")

    return {"imported": len(written), "ids": written}

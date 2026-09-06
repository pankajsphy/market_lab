"""FastAPI routes for the dashboard's tabs and chart cards. Thin CRUD, no
business logic -- routes call `CardsDB` directly, the same shape as
`annotations_routes` (and unlike the Portfolio tab's ledger-replay routes,
which earn a service layer).

Ids are minted client-side as uuids so a card can be rendered optimistically
before its POST lands.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .cards_db import CardsDB

router = APIRouter(prefix="/api")

# One shared instance, matching the other routers' default-path
# auto-creation on first use.
_db = CardsDB()


class TabIn(BaseModel):
    id: str
    name: str
    symbol: str | None = None


class TabUpdate(BaseModel):
    name: str | None = None
    symbol: str | None = None


class CardIn(BaseModel):
    id: str
    tab_id: str
    symbol: str | None = None
    ktype: str | None = None
    indicator_ktype: str | None = None
    lookback_days: int | None = None
    indicators: list[str] | None = None
    width: int | None = None
    height: int | None = None


class CardUpdate(BaseModel):
    symbol: str | None = None
    ktype: str | None = None
    indicator_ktype: str | None = None
    lookback_days: int | None = None
    indicators: list[str] | None = None
    width: int | None = None
    height: int | None = None


class OrderIn(BaseModel):
    ids: list[str]


def _set_fields(model: BaseModel) -> dict:
    """Only the fields the client actually sent -- so omitting `symbol`
    leaves it alone, while sending `""` clears it back to inheriting.
    """
    return model.model_dump(exclude_unset=True)


# --------------------------------------------------------------- tabs
@router.get("/tabs")
def get_tabs() -> list[dict]:
    """Every tab, in strip order. Seeds a first tab on a fresh install so
    the dashboard is never an empty page with no way forward.
    """
    tabs = _db.list_tabs()
    if not tabs:
        _db.create_tab("tab-default", "Charts")
        tabs = _db.list_tabs()
    return tabs


@router.post("/tabs")
def post_tab(body: TabIn) -> dict:
    kwargs = {"symbol": body.symbol} if body.symbol else {}
    return _db.create_tab(body.id, body.name, **kwargs)


@router.put("/tabs/order")
def put_tab_order(body: OrderIn) -> dict:
    # Declared before `/tabs/{tab_id}` so "order" isn't captured as an id.
    _db.reorder_tabs(body.ids)
    return {"ok": True}


@router.put("/tabs/{tab_id}")
def put_tab(tab_id: str, body: TabUpdate) -> dict:
    try:
        _db.update_tab(tab_id, **_set_fields(body))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/tabs/{tab_id}")
def delete_tab(tab_id: str) -> dict:
    try:
        _db.delete_tab(tab_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/tabs/{tab_id}/cards")
def get_cards(tab_id: str) -> list[dict]:
    return _db.list_cards(tab_id)


# -------------------------------------------------------------- cards
@router.post("/cards")
def post_card(body: CardIn) -> dict:
    fields = _set_fields(body)
    fields.pop("id", None)
    fields.pop("tab_id", None)
    return _db.create_card(body.id, body.tab_id, **fields)


@router.get("/cards/{card_id}")
def get_card(card_id: str) -> dict:
    try:
        return _db.get_card(card_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/cards/order")
def put_card_order(body: OrderIn) -> dict:
    _db.reorder_cards(body.ids)
    return {"ok": True}


@router.put("/cards/{card_id}")
def put_card(card_id: str, body: CardUpdate) -> dict:
    try:
        _db.update_card(card_id, **_set_fields(body))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.delete("/cards/{card_id}")
def delete_card(card_id: str) -> dict:
    try:
        _db.delete_card(card_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}

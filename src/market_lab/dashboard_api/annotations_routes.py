"""FastAPI routes for persisting user-drawn chart shapes/annotations, one
set per (symbol, ktype). Thin CRUD, no business logic -- routes call
`AnnotationsDB` directly (no separate service module), unlike the
Portfolio tab's ledger-replay routes.
"""

from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel

from .annotations_db import AnnotationsDB

router = APIRouter(prefix="/api/annotations")

# One shared instance, matching `PortfolioDB`'s own default-path
# auto-creation on first use.
_db = AnnotationsDB()


class AnnotationsIn(BaseModel):
    shapes: list[dict]
    annotations: list[dict]


@router.get("")
def get_annotations(symbol: str = Query(...), ktype: str = Query(...)) -> dict:
    saved = _db.get(symbol, ktype)
    return saved if saved is not None else {"shapes": [], "annotations": []}


@router.put("")
def put_annotations(body: AnnotationsIn, symbol: str = Query(...), ktype: str = Query(...)) -> dict:
    _db.upsert(symbol, ktype, body.shapes, body.annotations)
    return {"ok": True}


@router.delete("")
def delete_annotations(symbol: str = Query(...), ktype: str = Query(...)) -> dict:
    _db.clear(symbol, ktype)
    return {"ok": True}

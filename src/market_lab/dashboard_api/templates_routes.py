"""FastAPI routes for chart templates. Thin CRUD over `TemplatesDB`, the same
shape as `cards_routes`.

Ids are minted client-side as uuids, matching the cards routes, so a template
can appear in the menu before its POST lands.

The one piece of logic here is `unknown_ids` on a read: a template outlives
the catalog it was saved against, so it reports which of its ids the current
catalog no longer knows rather than failing to load. `chart_service` already
ignores unknown ids, so a stale template degrades to a working chart with
fewer overlays -- but silently, which is why the count is surfaced.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .indicators_catalog import is_known
from .templates_db import MAX_NAME_LENGTH, TemplatesDB

router = APIRouter(prefix="/api/templates")

_db = TemplatesDB()


class TemplateIn(BaseModel):
    id: str
    name: str = Field(..., min_length=1, max_length=MAX_NAME_LENGTH)
    ktype: str = "daily"
    indicator_ktype: str = ""
    lookback_days: int = Field(90, ge=1, le=5000)
    indicators: list[str] = Field(default_factory=list)


class TemplateUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=MAX_NAME_LENGTH)
    ktype: str | None = None
    indicator_ktype: str | None = None
    lookback_days: int | None = Field(None, ge=1, le=5000)
    indicators: list[str] | None = None


def _decorate(template: dict) -> dict:
    """Add the ids the current catalog no longer knows.

    Reported rather than removed: the template is the user's, and quietly
    editing what they saved would lose a selection that might come back when
    an indicator is renamed back or restored.
    """
    unknown = [i for i in template["indicators"] if not is_known(i)]
    return {**template, "unknown_ids": unknown}


@router.get("")
def list_templates() -> list[dict]:
    return [_decorate(t) for t in _db.list()]


@router.post("")
def create_template(body: TemplateIn) -> dict:
    try:
        created = _db.create(
            body.id, body.name,
            ktype=body.ktype, indicator_ktype=body.indicator_ktype,
            lookback_days=body.lookback_days, indicators=body.indicators,
        )
    except ValueError as exc:
        # A duplicate name is the user picking one already taken, not a server
        # fault -- 409 so the UI can offer to overwrite instead.
        status = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return _decorate(created)


@router.patch("/{template_id}")
def update_template(template_id: str, body: TemplateUpdate) -> dict:
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(status_code=400, detail="nothing to update")
    try:
        found = _db.update(template_id, **fields)
    except ValueError as exc:
        status = 409 if "already exists" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    if not found:
        raise HTTPException(status_code=404, detail="no such template")
    return _decorate(_db.get(template_id))


@router.delete("/{template_id}")
def delete_template(template_id: str) -> dict:
    if not _db.delete(template_id):
        raise HTTPException(status_code=404, detail="no such template")
    return {"id": template_id, "deleted": True}

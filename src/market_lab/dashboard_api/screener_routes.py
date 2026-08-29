"""FastAPI routes over the screener's saved runs.

Read-only: `scripts/run_screener.py` (the weekend batch job) stays the only
writer, exactly as the Streamlit viewer this replaces assumed. Thin CRUD
calling `ScreenerDB` directly, the same shape as `annotations_routes` and
`cards_routes`.
"""

from __future__ import annotations

import math

from fastapi import APIRouter, HTTPException

from market_lab.screener.db import ScreenerDB

router = APIRouter(prefix="/api/screener")

_db = ScreenerDB()


def _rows(df) -> list[dict]:
    """DataFrame -> JSON-safe records.

    NaN has to become None on the way out: it's a float as far as pandas is
    concerned, but it isn't valid JSON, and a screener run legitimately has
    gaps (a ticker with no sector, no market cap). numpy scalars need
    unboxing for the same reason.
    """
    records = []
    for row in df.to_dict(orient="records"):
        clean = {}
        for key, value in row.items():
            if hasattr(value, "item"):  # numpy scalar
                value = value.item()
            if isinstance(value, float) and math.isnan(value):
                value = None
            clean[key] = value
        records.append(clean)
    return records


@router.get("/runs")
def get_runs() -> list[str]:
    """Every saved run date, newest first."""
    return _db.list_run_dates()


@router.get("/runs/{run_date}")
def get_run(run_date: str) -> list[dict]:
    df = _db.get_run(run_date)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"No screener run for {run_date!r}")
    return _rows(df)

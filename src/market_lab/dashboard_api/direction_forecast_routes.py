"""Read-only access to forecasts already issued by the offline scorer."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from market_lab.data.router import market_of
from market_lab.forecasting.direction.store import ForecastStore

router = APIRouter(prefix="/api/forecasting/direction", tags=["forecasting"])
store = ForecastStore()


def _symbol(symbol: str) -> str:
    symbol = symbol.strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    return symbol


def _is_current(record: dict) -> bool:
    """Fail closed after the next likely session closes; history stays intact.

    Weekday arithmetic is only a conservative fallback, not a full exchange
    holiday calendar. A missed holiday may hide a still-pending forecast,
    never present a stale one as a new call.
    """
    try:
        if record.get("data_freshness") != "as_of":
            return False
        tz = ZoneInfo("Australia/Sydney" if record["market"] == "AU" else "America/New_York")
        now = datetime.now(tz)
        origin = datetime.fromisoformat(record["as_of"]).date()
        days = (now.date() - origin).days
        if days < 0 or days > 7 or origin.weekday() >= 5:
            return False
        business_days = sum((origin + timedelta(days=i)).weekday() < 5 for i in range(days))
        if business_days == 0:
            return now.weekday() < 5 and (now.hour, now.minute) >= (16, 30)
        return business_days == 1 and (now.weekday() >= 5 or (now.hour, now.minute) < (16, 30))
    except (ValueError, KeyError, TypeError):
        return False


@router.get("/latest")
def latest(symbol: str = Query(...)) -> dict:
    symbol = _symbol(symbol)
    found = store.latest(symbol)
    if found is not None:
        if _is_current(found):
            return found
        return {
            **found, "p_up": None, "p_not_up": None,
            "data_freshness": "stale", "no_call_reason": "stale forecast; see history",
        }
    return {
        "symbol": symbol, "market": market_of(symbol),
        "timeframe": "daily", "as_of": None, "target_bar_end": None,
        "p_up": None, "p_not_up": None, "model_version": None,
        "coverage": 0, "data_freshness": "unavailable",
        "no_call_reason": "no issued forecast", "outcome_up": None,
    }


@router.get("/history")
def history(symbol: str = Query(...), limit: int = Query(30, ge=1, le=100)) -> dict:
    symbol = _symbol(symbol)
    forecasts = store.history(symbol, limit=limit)
    return {"symbol": symbol, "count": len(forecasts), "forecasts": forecasts}

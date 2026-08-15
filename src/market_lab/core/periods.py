"""Human-friendly period presets (e.g. '1mo', '6mo', '1y') for analyze.py.

Resolves a preset into a (start_date, end_date) pair of 'YYYY-MM-DD' strings
suitable for MoomooClient.get_historical_klines(start=..., end=...).
"""

from __future__ import annotations

import datetime as dt

# Preset -> approximate number of calendar days to look back.
# ('ytd' and 'max' are handled specially below.)
_PRESET_DAYS = {
    "1d": 1,
    "5d": 5,
    "1mo": 30,
    "3mo": 91,
    "6mo": 182,
    "1y": 365,
    "2y": 730,
    "5y": 365 * 5,
    "10y": 365 * 10,
}

# Presets accepted on the command line, in the order they should be displayed.
PERIOD_CHOICES = [*list(_PRESET_DAYS), "ytd", "max"]

# Generous bar cap used when fetching by period rather than by explicit --days,
# so we don't accidentally truncate a long period to too few bars.
MAX_COUNT_FOR_PERIOD = 5000


def resolve_period(period: str, today: dt.date | None = None) -> tuple[str | None, str]:
    """Return (start_date, end_date) as 'YYYY-MM-DD' strings for a period preset.

    start_date is None for 'max' (let the API return as much history as it has).
    """
    today = today or dt.date.today()
    end_date = today.isoformat()

    if period == "max":
        return None, end_date

    if period == "ytd":
        start_date = dt.date(today.year, 1, 1).isoformat()
        return start_date, end_date

    if period not in _PRESET_DAYS:
        raise ValueError(f"Unknown period '{period}'. Choose from: {', '.join(PERIOD_CHOICES)}")

    start_date = (today - dt.timedelta(days=_PRESET_DAYS[period])).isoformat()
    return start_date, end_date

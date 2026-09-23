"""Scheduled events: earnings, and the macro calendar.

**Window-keyed, not symbol-keyed, and that inversion is the whole design.**
`get_earnings_calendar` is capped at a seven-day range but returns every
company reporting in it -- 33 US names in a typical week. Asking per symbol
would mean walking many windows per ticker; asking per window once serves
every ticker for free. So the cache key is the window, and a symbol lookup is
a dictionary hit against an already-fetched week.

The cache is process-lifetime and unbounded by time on purpose: a scheduled
date for a week that has already passed cannot change, and a few dozen small
frames is nothing. Only the window containing today is re-fetched, because a
company can still move an unannounced date inside it.

`pub_type` is carried everywhere because it decides which bar reacts.
Earnings BEFORE the open move that morning's candle; AFTER the close move the
next one. For anyone holding an option across the date, that is the
difference between one session of exposure and two.
"""

from __future__ import annotations

import datetime as dt
import threading

import pandas as pd
from moomoo import RET_OK

from market_lab.data.moomoo_frames import numeric

# The gateway's hard cap on one earnings query.
_WINDOW_DAYS = 7

# How far forward `next_earnings` will look before giving up. Six weeks
# comfortably covers a quarterly cycle; beyond that a date is rarely set.
_LOOKAHEAD_WINDOWS = 6

_EARNINGS_NUMERIC = (
    "eps_actual", "eps_predict", "revenue_actual", "revenue_predict",
    "ebit_actual", "ebit_predict", "option_volume", "iv", "iv_rank",
    "iv_percentile", "market_cap", "price",
)

_cache: dict[tuple[str, str], pd.DataFrame] = {}
_lock = threading.Lock()


def _market_name(market) -> str:
    return getattr(market, "name", None) or str(market)


def earnings_window(ctx, market, start: dt.date) -> pd.DataFrame:
    """Every company reporting in the seven days from `start`.

    Cached by (market, start). A past window is frozen; the window containing
    today is re-fetched each call because an unannounced date can still move
    inside it.
    """
    key = (_market_name(market), start.isoformat())
    today = dt.date.today()
    is_current = start <= today < start + dt.timedelta(days=_WINDOW_DAYS)

    if not is_current:
        with _lock:
            cached = _cache.get(key)
        if cached is not None:
            return cached

    end = start + dt.timedelta(days=_WINDOW_DAYS - 1)
    ret, data = ctx.get_earnings_calendar(
        market, begin_date=start.isoformat(), end_date=end.isoformat()
    )
    if ret != RET_OK:
        raise RuntimeError(f"get_earnings_calendar({start}..{end}) failed: {data}")

    frame = numeric(data if data is not None else pd.DataFrame(), _EARNINGS_NUMERIC)
    if not is_current:
        with _lock:
            _cache[key] = frame
    return frame


def next_earnings(ctx, market, code: str, *, from_date: dt.date | None = None) -> dict | None:
    """The next scheduled report for `code`, or None if none is set.

    Walks forward a window at a time, stopping at the first hit -- so a
    company reporting next week costs one call, and the windows it crosses
    are cached for every other symbol asked about afterwards.
    """
    start = from_date or dt.date.today()
    wanted = code.upper()

    for step in range(_LOOKAHEAD_WINDOWS):
        window_start = start + dt.timedelta(days=step * _WINDOW_DAYS)
        frame = earnings_window(ctx, market, window_start)
        if frame.empty or "security" not in frame.columns:
            continue

        hit = frame[frame["security"].astype(str).str.upper() == wanted]
        if hit.empty:
            continue

        row = hit.iloc[0]
        when = str(row["earnings_date"])
        try:
            days_away = (dt.date.fromisoformat(when) - start).days
        except ValueError:
            days_away = None
        return {
            "date": when,
            "days_away": days_away,
            # BEFORE the open moves that morning's bar; AFTER the close moves
            # the next one. One session of exposure versus two.
            "pub_type": str(row.get("pub_type", "")) or None,
            "period": str(row.get("period_text", "")) or None,
            "eps_estimate": row.get("eps_predict"),
        }
    return None


def clear_cache() -> None:
    """Drop the window cache. For tests, and for a long-running process that
    wants to re-read a week it has already seen."""
    with _lock:
        _cache.clear()

"""Calendar periods: the presets `analyze.py` accepts, and the completed
day/week/month slices that reference levels are cut from.

Two concerns, both about naming a stretch of calendar:

* `resolve_period` turns a preset ('1mo', '6mo', '1y') into a (start, end)
  pair of 'YYYY-MM-DD' strings for `MoomooClient.get_historical_klines`.
* `completed_periods` and `coarser_periods` slice a frame into finished
  days/weeks/months. Everything built on prior-period highs, lows and volume
  profiles (BigBeluga Market Concepts lessons 15 and 16) starts here.

`smc_luxalgo.compute_prior_period_high_low` is the single-period special case
of `completed_periods` -- it returns only the latest finished period, which is
what a chart overlay wants and what a historical sweep cannot use. It is left
alone deliberately: it is a pinned port of the LuxAlgo script with its own
tests, and the grouping convention here is copied from it rather than shared,
so a change to the port cannot silently move every reference level.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd

# How long each period is, for deciding which are coarser than a frame's own
# bars. Approximate on purpose: the comparison only has to separate 15min from
# daily from weekly, and a calendar-exact month would need a real calendar.
_PERIOD_SPAN = {
    "D": pd.Timedelta(days=1),
    "W": pd.Timedelta(days=7),
    "M": pd.Timedelta(days=30),
}

PERIOD_LABELS = {
    "D": ("PDH", "PDL"),
    "W": ("PWH", "PWL"),
    "M": ("PMH", "PML"),
}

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


def _period_keys(index, period: str) -> list:
    """A per-bar grouping key for the given period.

    A plain list rather than a `pd.Index` of tuples, matching
    `smc_luxalgo.compute_prior_period_high_low` and for its stated reason:
    elementwise `==`/`!=` against a tuple scalar on an Index of tuples is not
    reliably elementwise in pandas.
    """
    if period == "D":
        return [d.normalize() for d in index]
    if period == "W":
        return [d.isocalendar()[:2] for d in index]
    if period == "M":
        return [(d.year, d.month) for d in index]
    raise ValueError("period must be 'D', 'W', or 'M'")


def completed_periods(df: pd.DataFrame, period: str) -> list[tuple[object, pd.DataFrame]]:
    """Every *finished* day/week/month in `df`, oldest first, as (key, slice).

    The period containing the last bar is always excluded: it is still being
    written, so its high, low and volume profile are not yet facts. That
    exclusion is the whole reason this exists -- a reference level taken from
    an unfinished period is a level that can move after you have acted on it.

    Returns `[]` when `df` spans less than two of the period.
    """
    if df.empty:
        return []

    keys = _period_keys(df.index, period)
    current = keys[-1]

    out: list[tuple[object, pd.DataFrame]] = []
    seen: list = []
    for key in keys:
        if key != current and key not in seen:
            seen.append(key)
    for key in seen:
        mask = [k == key for k in keys]
        out.append((key, df.loc[mask]))
    return out


def coarser_periods(df: pd.DataFrame, candidates: tuple[str, ...] = ("D", "W", "M")) -> tuple[str, ...]:
    """Which reference periods are strictly coarser than `df`'s own bars.

    An intraday frame gets ("D", "W", "M"); a daily frame ("W", "M"); a weekly
    frame ("M",). The point is to never produce a trivial level: on a daily
    chart the "prior day high" is just the previous bar's high, which tells a
    reader nothing they cannot see, and drawing it as PDH implies a
    higher-timeframe reference that is not there.

    Same test `sr_map.frames_from_single` uses for resample tiers, so "too
    fine to be worth it" means one thing across the repo.
    """
    if len(df) < 2:
        return ()

    spacing = pd.Series(df.index).diff().median()
    if pd.isna(spacing) or spacing <= pd.Timedelta(0):
        return ()
    return tuple(p for p in candidates if _PERIOD_SPAN[p] > spacing)

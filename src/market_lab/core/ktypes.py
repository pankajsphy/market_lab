"""Human-friendly candle-interval aliases (e.g. '5min', '15min', '1h', '4h')
for --ktype flags, resolved to Moomoo's native KLType names (K_5M, K_15M,
K_60M, K_240M, ...).
"""

from __future__ import annotations

import math

# Friendly alias -> Moomoo KLType name. A few spellings map to the same
# KLType so '5m', '5min', and '5minute' all work interchangeably.
_ALIASES = {
    "1m": "K_1M", "1min": "K_1M", "1minute": "K_1M",
    "3m": "K_3M", "3min": "K_3M", "3minute": "K_3M",
    "5m": "K_5M", "5min": "K_5M", "5minute": "K_5M",
    "10m": "K_10M", "10min": "K_10M", "10minute": "K_10M",
    "15m": "K_15M", "15min": "K_15M", "15minute": "K_15M",
    "30m": "K_30M", "30min": "K_30M", "30minute": "K_30M",
    "60m": "K_60M", "60min": "K_60M", "1h": "K_60M", "1hr": "K_60M", "1hour": "K_60M",
    "120m": "K_120M", "2h": "K_120M", "2hr": "K_120M", "2hour": "K_120M",
    "180m": "K_180M", "3h": "K_180M", "3hr": "K_180M", "3hour": "K_180M",
    "240m": "K_240M", "4h": "K_240M", "4hr": "K_240M", "4hour": "K_240M",
    "1d": "K_DAY", "day": "K_DAY", "daily": "K_DAY",
    "1w": "K_WEEK", "week": "K_WEEK", "weekly": "K_WEEK",
    "1mo": "K_MON", "month": "K_MON", "monthly": "K_MON",
    "1q": "K_QUARTER", "quarter": "K_QUARTER", "quarterly": "K_QUARTER",
    "1y": "K_YEAR", "year": "K_YEAR", "yearly": "K_YEAR", "annual": "K_YEAR",
}

# The native Moomoo KLType names are always accepted too (case-insensitive).
_NATIVE = {
    "K_1M", "K_3M", "K_5M", "K_10M", "K_15M", "K_30M", "K_60M",
    "K_120M", "K_180M", "K_240M", "K_DAY", "K_WEEK", "K_MON", "K_QUARTER", "K_YEAR",
}

# Friendly aliases shown first (most useful for --help), then native names.
KTYPE_CHOICES = [*_ALIASES, *sorted(_NATIVE)]

# Approximate calendar minutes per bar (not trading minutes -- markets aren't
# open 24/7, so this deliberately overstates real bar density; used only for
# rough scaling/estimation, e.g. topdown.py's structure-candle downshift and
# MoomooClient's auto-computed `start` date). Keyed by native KLType name.
MINUTES_PER_BAR = {
    "K_1M": 1, "K_3M": 3, "K_5M": 5, "K_10M": 10, "K_15M": 15, "K_30M": 30,
    "K_60M": 60, "K_120M": 120, "K_180M": 180, "K_240M": 240,
    "K_DAY": 1440, "K_WEEK": 1440 * 7, "K_MON": 1440 * 30,
    "K_QUARTER": 1440 * 91, "K_YEAR": 1440 * 365,
}


# Used by estimate_bar_count. Deliberately generous (US's 6.5h is the longest
# session of the markets routed through OpenD -- HK is 5.5h, SH/SZ 4h), because
# this estimate feeds a `max_count` *cap*: over-estimating just leaves headroom,
# under-estimating silently truncates the window. That's the opposite of the
# trade-off MoomooClient._estimate_calendar_days makes -- see its docstring.
_TRADING_MINUTES_PER_DAY = 6.5 * 60
_TRADING_DAYS_PER_WEEK = 5


def estimate_bar_count(ktype: str, calendar_days: int) -> int:
    """Roughly how many bars of `ktype` fall within `calendar_days`.

    The inverse of `MoomooClient._estimate_calendar_days`, and the reason
    `data.router` can ask Moomoo for a whole lookback window rather than
    the client's 180-bar default. Errs long: see `_TRADING_MINUTES_PER_DAY`.
    """
    minutes_per_bar = MINUTES_PER_BAR.get(ktype, 1440)
    trading_days = calendar_days * (_TRADING_DAYS_PER_WEEK / 7)
    if minutes_per_bar >= 1440:
        bars = trading_days / (minutes_per_bar / 1440)
    else:
        bars = trading_days * (_TRADING_MINUTES_PER_DAY / minutes_per_bar)
    return max(math.ceil(bars), 1)


def resolve_ktype(value: str) -> str:
    """Resolve a friendly interval string (or a native K_* name) to a Moomoo
    KLType name, case-insensitively -- '4h', '4H', 'K_240M', and 'k_240m' all
    resolve to 'K_240M'.

    Raises:
        ValueError: if `value` doesn't match any known alias or native name.
    """
    lower = value.strip().lower()
    if lower in _ALIASES:
        return _ALIASES[lower]

    upper = value.strip().upper()
    if upper in _NATIVE:
        return upper

    raise ValueError(f"Unknown candle interval '{value}'. Choose from: {', '.join(KTYPE_CHOICES)}")

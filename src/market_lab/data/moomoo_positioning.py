"""Who is positioned how: short interest, short volume, and capital flow.

None of this is price. It is the other side of the tape -- how much of a name
is sold short, how much of today's volume printed short, and whether money is
arriving in large orders or small ones. Grouped together because they answer
the same question and are read together, and kept apart from `moomoo_extras`
(quota, watchlist, market state) which is about the gateway rather than a
security.

**Two short measurements that are constantly confused.** They are not the
same number and must never be averaged or shown unlabelled:

- `short_interest` is the twice-monthly settlement-date report: how many
  shares are held short, as a percentage of float, with days-to-cover. This
  is the one people mean by "short interest", and it is the direct analogue
  of `data.asic_shorts` for US names.
- `daily_short_volume` is the fraction of one day's volume that printed on
  the short side, reported per exchange (`nasdaq_shares_short` +
  `nyse_shares_short`). Measured across six liquid names on 2026-09-22 it
  ranged **10.7% to 14.7%** -- AAPL 10.7, NVDA 11.7, TSLA 11.4, NFLX 14.0,
  MRNA 14.7, MRVL 14.0. Note this is *exchange-reported*, not the FINRA
  consolidated figure that includes off-exchange prints and runs far higher;
  do not compare the two.

The gap between them is an order of magnitude and is the whole reason they
must be labelled: AAPL on the same day was 10.7% of daily volume printed
short, but only **0.957%** of float held short. Reading the first as the
second says a tenth of Apple is sold short, which is off by 11x.

Coverage is decided by `data.coverage`, not here: both short datasets are
US/HK only, and this account has no AU entitlement at all.
"""

from __future__ import annotations

import pandas as pd
from moomoo import RET_OK, PeriodType

from market_lab.data.moomoo_frames import as_frame, numeric

# The columns the SDK can fill with the string "N/A". Declared rather than
# inferred, because a column that happens to be all placeholders on one call
# would otherwise stay text and compare wrong later.
_SHORT_INTEREST_NUMERIC = (
    "shares_short", "short_percent", "avg_daily_share_volume", "days_to_cover",
    "close_price", "last_close_price",
)
_SHORT_VOLUME_NUMERIC = (
    "total_shares_short", "nasdaq_shares_short", "nyse_shares_short",
    "short_percent", "volume", "close_price", "last_close_price",
    "daily_trade_avg_ratio",
)
_FLOW_NUMERIC = (
    "in_flow", "main_in_flow", "super_in_flow", "big_in_flow",
    "mid_in_flow", "sml_in_flow",
)
_DISTRIBUTION_NUMERIC = (
    "capital_in_super", "capital_in_big", "capital_in_mid", "capital_in_small",
    "capital_out_super", "capital_out_big", "capital_out_mid", "capital_out_small",
)

# `get_short_interest` and `get_daily_short_volume` return (ret, us, hk) --
# one frame per market rather than the usual single frame.
_US, _HK = 0, 1


def _require(ret, data, call: str):
    if ret != RET_OK:
        raise RuntimeError(f"{call} failed: {data}")
    return data


def short_interest(ctx, code: str, *, num: int = 40) -> pd.DataFrame:
    """Settlement-date short interest for one US or HK symbol.

    The SDK returns a US frame and an HK frame side by side; the market is
    read off the code rather than guessed, because the two have different
    schemas and silently taking the wrong one yields an empty result that
    looks like "nothing is short".
    """
    ret, *frames = ctx.get_short_interest(code, num=num)
    _require(ret, frames, f"get_short_interest({code!r})")
    which = _HK if code.upper().startswith("HK.") else _US
    return numeric(as_frame(frames[which]), _SHORT_INTEREST_NUMERIC)


def daily_short_volume(ctx, code: str, *, num: int = 40) -> pd.DataFrame:
    """Daily short volume as a share of consolidated volume.

    See the module docstring: this is *not* short interest, and the two are
    routinely conflated.
    """
    ret, *frames = ctx.get_daily_short_volume(code, num=num)
    _require(ret, frames, f"get_daily_short_volume({code!r})")
    which = _HK if code.upper().startswith("HK.") else _US
    return numeric(as_frame(frames[which]), _SHORT_VOLUME_NUMERIC)


# ------------------------------------------------------------- full history
# Both short feeds page backwards, newest first, with the next page's key in
# the frame's `attrs["next_key"]` ("-1" at the end). Depth, measured on GME
# 2026-10-12: short interest 170 reports back to 2019-09-13; daily short
# volume at least 1,500 sessions back to 2020-10.
_MAX_PAGES = 60


def _paged_history(ctx, method: str, code: str, numeric_cols, *, newer_than: int | None) -> pd.DataFrame:
    """Every row newer than `newer_than` (a unix timestamp), oldest first.

    Paced by the measured short-endpoint budget, and one refusal is retried
    after a full window rather than failing a long backfill on its last page.
    """
    from market_lab.data.moomoo_limits import is_rate_limited, limiter

    pace = limiter("short")
    which = _HK if code.upper().startswith("HK.") else _US
    frames, key = [], None
    for _ in range(_MAX_PAGES):
        for attempt in range(2):
            pace.acquire()
            ret, *out = getattr(ctx, method)(code, next_key=key, num=50)
            if ret == RET_OK or attempt or not is_rate_limited(out[0]):
                break
            pace.forget()
            import time
            time.sleep(31)
        _require(ret, out, f"{method}({code!r})")
        page = out[which]
        if page is None or page.empty:
            break
        frames.append(page)
        key = page.attrs.get("next_key")
        oldest = pd.to_numeric(page["timestamp"], errors="coerce").min()
        if not key or key == "-1" or (newer_than is not None and oldest <= newer_than):
            break
    if not frames:
        return pd.DataFrame()
    frame = numeric(pd.concat(frames, ignore_index=True), numeric_cols)
    frame["timestamp"] = pd.to_numeric(frame["timestamp"], errors="coerce")
    if newer_than is not None:
        frame = frame[frame["timestamp"] > newer_than]
    return frame.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)


def recent_short_volume(ctx, code: str, sessions: int) -> pd.DataFrame:
    """The newest `sessions` of daily short volume, oldest first (a page is 50)."""
    from market_lab.data.moomoo_limits import limiter

    which = _HK if code.upper().startswith("HK.") else _US
    frames, key = [], None
    while sum(len(f) for f in frames) < sessions:
        limiter("short").acquire()
        ret, *out = ctx.get_daily_short_volume(code, next_key=key, num=50)
        _require(ret, out, f"get_daily_short_volume({code!r})")
        page = out[which]
        if page is None or page.empty:
            break
        frames.append(page)
        key = page.attrs.get("next_key")
        if not key or key == "-1":
            break
    if not frames:
        return pd.DataFrame()
    frame = numeric(pd.concat(frames, ignore_index=True), _SHORT_VOLUME_NUMERIC)
    frame["timestamp"] = pd.to_numeric(frame["timestamp"], errors="coerce")
    return frame.drop_duplicates("timestamp").sort_values("timestamp").tail(sessions).reset_index(drop=True)


def short_interest_history(ctx, code: str, *, newer_than: int | None = None) -> pd.DataFrame:
    """Every settlement-date report, oldest first (see `short_interest`)."""
    return _paged_history(ctx, "get_short_interest", code, _SHORT_INTEREST_NUMERIC, newer_than=newer_than)


def short_volume_history(ctx, code: str, *, newer_than: int | None = None) -> pd.DataFrame:
    """Every session's exchange-reported short share of volume, oldest first."""
    return _paged_history(ctx, "get_daily_short_volume", code, _SHORT_VOLUME_NUMERIC, newer_than=newer_than)


def capital_flow(ctx, code: str, *, period: str = "intraday",
                 start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """Money in and out for one symbol, split by order size.

    `period` is "intraday" (today, minute by minute), "day", "week" or
    "month". Daily and coarser accept a date range and are what a chart panel
    wants; intraday is the live view. Verified live: intraday returns ~391
    rows, daily ~79 over a quarter.
    """
    period_type = getattr(PeriodType, period.upper())
    if period_type == PeriodType.INTRADAY:
        ret, data = ctx.get_capital_flow(code, period_type=period_type)
    else:
        ret, data = ctx.get_capital_flow(code, period_type=period_type, start=start, end=end)
    _require(ret, data, f"get_capital_flow({code!r})")
    return numeric(as_frame(data), _FLOW_NUMERIC)


def capital_distribution(ctx, code: str) -> pd.DataFrame:
    """Today's capital in/out bucketed by order size (super/big/mid/small)."""
    ret, data = ctx.get_capital_distribution(code)
    _require(ret, data, f"get_capital_distribution({code!r})")
    return numeric(as_frame(data), _DISTRIBUTION_NUMERIC)


# --------------------------------------------------------------- US trend
# The Analysis page's short-interest panel was built for ASIC's feed. Rather
# than grow a second panel with its own layout, the US reading is shaped into
# the same envelope: a level, where that level sits against its own history,
# and which way it is moving. The fields that genuinely have no US analogue
# (ASIC's cross-market rank) are left absent rather than invented, and the two
# US-only extras -- days to cover, and today's short share of volume -- are
# added alongside.
_LOOKBACKS = {"change_1w": 7, "change_1m": 30, "change_3m": 90}


def _as_of(frame: pd.DataFrame, days_ago: int):
    """The reading closest to `days_ago` days before the latest one."""
    if len(frame) < 2:
        return None
    target = frame["timestamp"].iloc[0] - days_ago * 86_400
    older = frame[frame["timestamp"] <= target]
    return older.iloc[0] if not older.empty else None


def us_short_trend(ctx, code: str, *, num: int = 40) -> dict | None:
    """US short interest shaped like `asic_shorts.short_trend`'s payload.

    Returns None when the feed has nothing for the symbol, which is "not
    reported" rather than "zero shorted" -- the same distinction the ASIC
    path makes.
    """
    history = short_interest(ctx, code, num=num)
    if history.empty:
        return None

    # Newest first, which is how the feed returns it; assert rather than
    # assume, because every lookback below depends on the ordering.
    history = history.sort_values("timestamp", ascending=False).reset_index(drop=True)
    latest = history.iloc[0]

    percent = float(latest["short_percent"])
    shares_short = float(latest["shares_short"])
    # The feed gives the percentage and the share count but not the float, so
    # the denominator is derived rather than reported.
    shares_on_issue = shares_short / (percent / 100.0) if percent else None

    out = {
        "code": code,
        "report_date": str(latest["timestamp_str"]),
        "percent": percent,
        "short_shares": shares_short,
        "shares_on_issue": shares_on_issue,
        "days_to_cover": float(latest["days_to_cover"]),
        "avg_daily_share_volume": float(latest["avg_daily_share_volume"]),
        "observations": len(history),
    }

    for field, days in _LOOKBACKS.items():
        older = _as_of(history, days)
        out[field] = percent - float(older["short_percent"]) if older is not None else None

    if len(history) >= 2:
        below = (history["short_percent"] < percent).sum()
        out["percentile"] = round(below / len(history) * 100, 1)

    # Today's short share of traded volume -- a different measurement, carried
    # separately and never folded into `percent`. See the module docstring.
    try:
        volume = daily_short_volume(ctx, code, num=1)
        if not volume.empty:
            out["daily_short_percent"] = float(volume["short_percent"].iloc[0])
            out["daily_short_date"] = str(volume["timestamp_str"].iloc[0])
    except Exception:
        pass  # the level is the point; the day's flow is a bonus

    return out

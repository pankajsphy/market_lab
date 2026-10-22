"""Options, at the level of the underlying rather than the contract.

The cheapest and most decision-relevant options question is not "what is
this strike worth" but "is volatility expensive right now, and which way is
the option market leaning". One call answers both.

**IV rank and IV percentile are different numbers and are constantly
swapped.** Rank is where current IV sits between its 52-week low and high;
percentile is the fraction of days in that year on which IV was *lower*.
NFLX on 2026-09-23 read rank 64.3 and percentile 84.1 -- IV is two thirds of
the way up its range, but higher than it has been on five days in six.
A skewed distribution separates them, and quoting one as the other misreads
how unusual the current level is.

Put/call ratios come in two flavours here and they answer different
questions: **volume** is today's positioning, **open interest** is the
standing book. A high put/call volume against a balanced OI is a day of
hedging; a high ratio in both is a position that has been building.
"""

from __future__ import annotations

import pandas as pd
from moomoo import RET_OK

from market_lab.data.moomoo_frames import as_frame, numeric, scrub

_OVERVIEW_NUMERIC = (
    "call_volume", "put_volume", "call_open_interest", "put_open_interest",
    "iv", "iv_rank", "iv_percentile", "pre_iv",
    "hv_30d", "hv_30d_percentile", "hv_60d", "hv_60d_percentile",
    "hv_90d", "hv_90d_percentile", "hv_120d", "hv_120d_percentile",
    "hv_365d", "hv_365d_percentile",
)


def underlying_overview(ctx, code: str) -> dict:
    """Volatility and positioning for one underlying.

    Returns `{}` when the symbol has no listed options, which is an ordinary
    answer rather than an error -- most tickers do not.
    """
    ret, data = ctx.get_option_underlying_overview([code])
    if ret != RET_OK:
        raise RuntimeError(f"get_option_underlying_overview({code!r}) failed: {data}")
    if data is None or data.empty:
        return {}

    frame = numeric(data, _OVERVIEW_NUMERIC)
    row = frame.iloc[0]
    out = {k: scrub(row[k]) for k in frame.columns}

    # A symbol with no listed options still comes back as a row -- name and
    # code filled, every measure null. That is "no options", not "options
    # whose IV happens to be unknown", so it is reported as nothing at all
    # rather than as a row of blanks a caller has to re-test field by field.
    if out.get("iv") is None and out.get("call_open_interest") is None:
        return {}

    # Ratios rather than raw pairs: the pair is what the feed gives, the
    # ratio is what anyone actually reads. Guarded because a thinly traded
    # name can have a zero call side.
    for name, put, call in (
        ("put_call_volume_ratio", "put_volume", "call_volume"),
        ("put_call_oi_ratio", "put_open_interest", "call_open_interest"),
    ):
        p, c = out.get(put), out.get(call)
        out[name] = round(p / c, 3) if p is not None and c else None

    # IV against realised. The spread is the option market's premium over
    # what the stock has actually been doing, which is the whole question for
    # anyone selling or buying premium.
    iv, hv = out.get("iv"), out.get("hv_30d")
    out["iv_minus_hv30"] = round(iv - hv, 2) if iv is not None and hv is not None else None
    return out


def expirations(ctx, code: str) -> list[str]:
    """Listed expiry dates, soonest first."""
    ret, data = ctx.get_option_expiration_date(code)
    if ret != RET_OK:
        raise RuntimeError(f"get_option_expiration_date({code!r}) failed: {data}")
    if data is None or data.empty:
        return []
    return [str(d) for d in data["strike_time"]]


# ------------------------------------------------------------ contracts
# Greeks live on the option *snapshot*, not on the chain. The chain gives
# identity -- strike, expiry, right, lot size -- and nothing about what the
# contract is currently worth or how it will move. Reading the chain alone
# and concluding the entitlement excludes Greeks is the natural wrong turn.
_GREEK_NUMERIC = (
    "last_price", "open_price", "high_price", "low_price", "prev_close_price",
    "bid_price", "ask_price", "bid_vol", "ask_vol",
    "volume", "turnover", "option_strike_price",
    "option_implied_volatility", "option_delta", "option_gamma", "option_vega",
    "option_theta", "option_rho", "option_open_interest", "option_net_open_interest",
    "option_contract_multiplier", "option_contract_size",
    "option_expiry_date_distance", "option_premium",
)

# What a caller actually reads, in the order it is read.
#
# **Bid and ask were missing here until a simulator needed them**, though the
# snapshot has carried them all along -- the equity route keeps them from this
# same SDK call. Their absence was a quiet loss: `last_price` on an option can
# be hours old, and without a quote there is no way to tell a real price from
# a stale one, no mid to value a position at, and no spread to charge for
# entering it. NFLX's 69 put quotes 0.36 x 0.38 against a last of 0.37.
_GREEK_FIELDS = (
    "code", "name", "option_type", "option_strike_price",
    "bid_price", "ask_price", "bid_vol", "ask_vol",
    "last_price", "prev_close_price", "update_time",
    "option_implied_volatility", "option_delta", "option_gamma", "option_vega",
    "option_theta", "option_rho", "option_open_interest", "volume",
    "option_contract_multiplier", "option_expiry_date_distance",
)

# The gateway's snapshot takes up to 400 codes per call.
_SNAPSHOT_BATCH = 200


def option_snapshot(ctx, codes: list[str]) -> pd.DataFrame:
    """Live prices and Greeks for specific option contracts.

    Batched: the gateway caps a snapshot at 400 codes, and a chain with every
    expiry selected passes that easily. Batching here rather than at each
    call site means no caller has to remember.
    """
    if not codes:
        return pd.DataFrame()

    frames = []
    for i in range(0, len(codes), _SNAPSHOT_BATCH):
        batch = codes[i:i + _SNAPSHOT_BATCH]
        ret, data = ctx.get_market_snapshot(batch)
        if ret != RET_OK:
            raise RuntimeError(f"get_market_snapshot({len(batch)} options) failed: {data}")
        if data is not None and not data.empty:
            frames.append(data)
    if not frames:
        return pd.DataFrame()

    merged = numeric(pd.concat(frames, ignore_index=True), _GREEK_NUMERIC)
    keep = [c for c in _GREEK_FIELDS if c in merged.columns]
    return merged[keep]


def chain(ctx, code: str, expiry: str) -> pd.DataFrame:
    """Every listed strike for one expiry, with its Greeks.

    Two calls, not one: the chain names the contracts and the snapshot prices
    them. `expiry` is a single date -- the gateway accepts a range but caps it
    at 30 days, and one expiry at a time is what a reader looks at anyway.
    """
    ret, contracts = ctx.get_option_chain(code, start=expiry, end=expiry)
    if ret != RET_OK:
        raise RuntimeError(f"get_option_chain({code!r}, {expiry}) failed: {contracts}")
    if contracts is None or contracts.empty:
        return pd.DataFrame()

    greeks = option_snapshot(ctx, list(contracts["code"]))
    if greeks.empty:
        return pd.DataFrame()
    # The snapshot names the strike `option_strike_price`, the chain calls it
    # `strike_price`. Sorting on the snapshot's own name avoids a merge that
    # would only be re-deriving what the snapshot already carries.
    return greeks.sort_values(["option_type", "option_strike_price"]).reset_index(drop=True)


def unusual_activity(ctx, *, market=None, count: int = 30) -> pd.DataFrame:
    """Recent outsized option prints across the market.

    Discovery rather than analysis: this is the one options view not keyed to
    a symbol you already chose.
    """
    from moomoo import OptionMarket

    ret, data = ctx.get_option_event(market or OptionMarket.US_SECURITY, count=count)
    if ret != RET_OK:
        raise RuntimeError(f"get_option_event failed: {data}")

    frame = as_frame(data, key="event_list")
    if frame.empty:
        return frame
    return numeric(frame, ("price", "volume", "turnover"))


# ----------------------------------------------------------------- history

# A paged endpoint that kept handing back a next-page key would otherwise loop
# for as long as the gateway let it. Three years is four pages.
_MAX_HISTORY_PAGES = 40


def _paged(fn, code: str, begin: str, end: str) -> pd.DataFrame:
    """Every page of a history endpoint, or an error -- never a silent part.

    A gateway that hands back the same page key twice, or keeps paging past
    the cap, would otherwise end the loop with a truncated history that looks
    complete. (Upstreamed from market_lab_sim, which made it refuse.)
    """
    frames, key, seen = [], None, set()
    for _ in range(_MAX_HISTORY_PAGES):
        ret, data, key = fn(code, begin_time=begin, end_time=end, page_req_key=key)
        if ret != RET_OK:
            raise RuntimeError(f"{fn.__name__}({code!r}, {begin}..{end}) failed: {data}")
        if data is not None and not data.empty:
            frames.append(data)
        if not key:
            return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if repr(key) in seen:
            raise RuntimeError(f"{fn.__name__}({code!r}) repeated a page key; refusing partial history")
        seen.add(repr(key))
    raise RuntimeError(f"{fn.__name__}({code!r}) exceeded {_MAX_HISTORY_PAGES} pages; refusing partial history")


def underlying_history(ctx, code: str, begin: str, end: str) -> pd.DataFrame:
    """Daily IV, 30-day realised vol and put/call positioning for one underlying.

    Two endpoints joined on the session date. Their `hv` is the **30-day**
    realised figure -- checked against the overview's `hv_30d`, which it
    matches to the third decimal -- and `iv` is the same headline IV the
    overview reports. Prices are split-adjusted (NVDA reads ~$41 in 2023).

    `hv` is a 21-*session* close-to-close figure despite the name: recomputed
    from these closes it matches at 21 sessions (mean error 0.3-0.5 points
    on NVDA and AAPL) and is 2.5-3 points off at 30.

    Volume on the very first session of a range can come back as zeros with
    an 'N/A' ratio, and the newest session's open interest as zeros because
    OI is published a day late; both are kept as missing, not as zero.

    Returns one row per session, oldest first, with columns: session, iv,
    hv30, underlying_price, call_volume, put_volume, call_oi, put_oi.
    """
    vol = _paged(ctx.get_option_underlying_his_volatility, code, begin, end)
    if vol.empty:
        return pd.DataFrame()
    vol = numeric(vol, ("iv", "hv", "underlying_price"))
    out = vol.rename(columns={"time": "session", "hv": "hv30"})[["session", "iv", "hv30", "underlying_price"]]

    stats = _paged(ctx.get_option_underlying_his_statistic, code, begin, end)
    if not stats.empty:
        stats = numeric(stats, ("call_volume", "put_volume", "call_open_interest", "put_open_interest"))
        stats = stats.rename(columns={"time": "session", "call_open_interest": "call_oi",
                                      "put_open_interest": "put_oi"})
        # A session with no volume at all on either side is the feed's
        # placeholder, not a market where nothing traded.
        dead = (stats["call_volume"].fillna(0) == 0) & (stats["put_volume"].fillna(0) == 0)
        stats.loc[dead, ["call_volume", "put_volume"]] = float("nan")
        # Open interest is published a day late, so the newest session reads
        # 0 / 0 until the next day's fetch fills it. Zero on both sides is
        # "not yet known"; storing it as zero would read as a book that
        # emptied overnight.
        unpublished = (stats["call_oi"].fillna(0) == 0) & (stats["put_oi"].fillna(0) == 0)
        stats.loc[unpublished, ["call_oi", "put_oi"]] = float("nan")
        out = out.merge(stats[["session", "call_volume", "put_volume", "call_oi", "put_oi"]],
                        on="session", how="left")
    else:
        for col in ("call_volume", "put_volume", "call_oi", "put_oi"):
            out[col] = float("nan")
    return out.drop_duplicates("session").sort_values("session").reset_index(drop=True)

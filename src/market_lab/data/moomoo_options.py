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

from moomoo import RET_OK

from market_lab.data.moomoo_frames import numeric, scrub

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

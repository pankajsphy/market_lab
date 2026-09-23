"""Company facts, analyst opinion and valuation, for one symbol.

What a chart cannot tell you: who runs the company, what sell-side analysts
think it is worth, and where its multiple sits against its own history. None
of it is price and none of it is measurable as a setup -- it is context for a
question, which is why it surfaces on the Analysis page rather than anywhere
a backtest can reach.

**Analyst targets are opinion, and dated opinion at that.** The consensus is
a mean of whatever each house last published, and houses reaffirm stale
numbers for months -- BMO's NFLX target has read the same since January. It
is reported with its date and its spread rather than as a single number, so
a reader can see how wide the disagreement is before leaning on the average.

Shapes here are inconsistent enough to be worth naming. `get_company_profile`
returns a *long* frame of name/value pairs rather than one wide row;
`get_research_analyst_consensus` returns a flat dict; `get_research_rating_summary`
returns a dict wrapping a list of institutions, each wrapping its own list of
ratings. `moomoo_frames` absorbs the rest.
"""

from __future__ import annotations

from moomoo import RET_OK

from market_lab.data.moomoo_frames import scrub


def _require(ret, data, call: str):
    if ret != RET_OK:
        raise RuntimeError(f"{call} failed: {data}")
    return data


def company_profile(ctx, code: str) -> dict:
    """The profile as a flat dict.

    The SDK returns 18 rows of `name`/`value`, not one row of 18 columns, so
    this pivots rather than reading positionally -- the row order is the
    provider's and is not guaranteed.
    """
    ret, data = ctx.get_company_profile(code)
    _require(ret, data, f"get_company_profile({code!r})")
    if data is None or data.empty:
        return {}
    return {str(r["name"]): scrub(r["value"]) for _, r in data.iterrows()}


def analyst_consensus(ctx, code: str) -> dict:
    """Sell-side price targets and the buy/hold/sell split.

    Already flat. `total` is the number of analysts behind it, which is the
    difference between a consensus and one person's guess.
    """
    ret, data = ctx.get_research_analyst_consensus(code)
    _require(ret, data, f"get_research_analyst_consensus({code!r})")
    return {k: scrub(v) for k, v in (data or {}).items()}


def rating_summary(ctx, code: str, *, limit: int = 6) -> list[dict]:
    """The most recent rating from each of the last few institutions.

    Each institution carries its whole rating history; only the newest is
    kept. A house that has reaffirmed the same target six times would
    otherwise dominate the list and read as six independent opinions.
    """
    ret, data = ctx.get_research_rating_summary(code)
    _require(ret, data, f"get_research_rating_summary({code!r})")

    out: list[dict] = []
    for entry in (data or {}).get("inst_rating_summary_list", [])[:limit]:
        info = entry.get("institution_info", {}) or {}
        ratings = entry.get("rating_item_list", []) or []
        if not ratings:
            continue
        newest = max(ratings, key=lambda r: r.get("recommendation_date", 0))
        out.append({
            "institution": scrub(info.get("institution_name")),
            "rating": scrub(newest.get("rating")),
            "target_price": scrub(newest.get("target_price")),
            "date": scrub(newest.get("recommendation_date_str")),
        })
    return out


def valuation(ctx, code: str, *, valuation_type: str | None = None) -> dict:
    """Where the multiple sits now, and against its own history.

    Defaults to whatever the gateway considers this security's primary
    measure (PE for most equities) rather than forcing one -- a loss-making
    company has no meaningful PE and the provider knows that better than a
    hardcoded choice here would.
    """
    ret, data = (
        ctx.get_valuation_detail(code, valuation_type=valuation_type)
        if valuation_type else ctx.get_valuation_detail(code)
    )
    _require(ret, data, f"get_valuation_detail({code!r})")
    data = data or {}
    trend = data.get("trend", {}) or {}
    return {
        "valuation_type": scrub(data.get("valuation_type")),
        "current": scrub(trend.get("current_value")),
        "average": scrub(trend.get("average_value")),
        "as_of": scrub(data.get("last_update_time_str")),
    }


def corporate_actions(ctx, code: str, *, since: str | None = None) -> list[dict]:
    """Ex-dividend dates and splits, newest last.

    **Dates only, never prices.** `get_rehab` also carries adjustment
    factors and unadjusted reference prices, and the charts here fetch
    `autype="QFQ"` (forward-adjusted). Drawing a raw rehab price onto an
    adjusted series would put the marker at the wrong level, silently and by
    exactly the adjustment. The date is consistent across both, so that is
    all this returns.

    A split is reported as its ratio rather than as base/ert, because
    "4-for-1" is what a reader recognises and the pair is not.
    """
    ret, data = ctx.get_rehab(code)
    _require(ret, data, f"get_rehab({code!r})")
    if data is None or data.empty:
        return []

    out: list[dict] = []
    for _, row in data.iterrows():
        date = scrub(row.get("ex_div_date"))
        if not date or (since and str(date) < since):
            continue

        cash = scrub(row.get("per_cash_div"))
        split_base, split_ert = scrub(row.get("split_base")), scrub(row.get("split_ert"))
        if split_base and split_ert:
            out.append({
                "date": str(date), "kind": "split",
                # base:ert is shares-before:shares-after, so ert/base is the
                # multiplier a reader knows ("4-for-1").
                "detail": f"{split_ert:g}-for-{split_base:g} split",
            })
        elif cash:
            out.append({"date": str(date), "kind": "dividend",
                        "detail": f"ex-dividend {cash:g}"})
    return sorted(out, key=lambda a: a["date"])

"""Choose the names the squeeze measurement runs on, once, and write them down.

Two groups: the US watchlist (the names this is for) and the most heavily
shorted common stocks today from moomoo's short-selling rank (so squeezes
occur in the sample at all -- megacaps almost never do it).

**The ranking is mostly noise at the top and is filtered hard.** On
2026-10-12 the first page by short-position ratio was ETFs (XRT, XBI, KRE),
2x leveraged ETFs, and depositary preferred shares reading over 1,000% "short
of float". Kept: moomoo `stock_type == STOCK`, price >= $3, a ratio of
at most 100%, and no preferred / depositary / warrant / unit lines.

**Selection bias, stated rather than hidden.** These are names heavily
shorted *today*. Each historical report is still judged on its own short
interest at the time, but the sample leans toward names that stayed shorted
-- often because they kept falling. Rerunning this script picks a different
set; the measurement reads the file, so it measures the same names until
the file is deliberately rebuilt.

Usage: uv run python scripts/build_squeeze_universe.py [--ranked 60]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "config" / "squeeze_universe.csv"


def ranked_names(ctx, want: int) -> list[dict]:
    from moomoo import Market, RankSortDir, RET_OK, ShortSellingSortField

    from market_lab.data.moomoo_limits import limiter
    from market_lab.probabilities.squeeze import common_stocks

    pace = limiter("short_rank")
    picked: list[dict] = []
    for offset in range(0, 1400, 35):
        pace.acquire()
        ret, data = ctx.get_short_selling_rank(market=Market.US, sort_field=ShortSellingSortField.POSITION_RATIO,
                                               sort_dir=RankSortDir.DESCENDING, count=35, offset=offset)
        if ret != RET_OK:
            raise RuntimeError(f"get_short_selling_rank failed: {data}")
        _, page = data
        if page is None or page.empty:
            break
        for r in common_stocks(ctx, page).itertuples(index=False):
            if len(picked) < want:
                picked.append({"symbol": r.security.split(".", 1)[1], "source": "short_rank",
                               "short_ratio_at_pick": float(r.short_position_ratio), "name": r.name})
        if len(picked) >= want:
            break
    return picked


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ranked", type=int, default=60, help="heavily shorted names to add")
    args = parser.parse_args()

    from moomoo import OpenQuoteContext

    from market_lab.data.router import market_of
    from market_lab.watchlist import load_watchlist

    rows = [{"symbol": t.ticker, "source": "watchlist", "short_ratio_at_pick": "", "name": ""}
            for t in load_watchlist() if market_of(t.ticker) == "US"]
    seen = {r["symbol"] for r in rows}
    ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
    try:
        for r in ranked_names(ctx, args.ranked + len(seen)):
            if r["symbol"] not in seen and sum(x["source"] == "short_rank" for x in rows) < args.ranked:
                rows.append(r)
                seen.add(r["symbol"])
    finally:
        ctx.close()

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as fh:
        fh.write(f"# picked {dt.date.today().isoformat()} by scripts/build_squeeze_universe.py -- see its docstring\n")
        writer = csv.DictWriter(fh, fieldnames=["symbol", "source", "short_ratio_at_pick", "name"])
        writer.writeheader()
        writer.writerows(rows)
    by = {s: sum(r["source"] == s for r in rows) for s in ("watchlist", "short_rank")}
    print(f"wrote {len(rows)} names to {OUT} ({by['watchlist']} watchlist, {by['short_rank']} heavily shorted)")


if __name__ == "__main__":
    main()

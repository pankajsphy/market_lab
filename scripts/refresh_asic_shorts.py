"""Fill the ASIC short-position cache, and show where the watchlist sits.

Two jobs, because they want the same download:

    python scripts/refresh_asic_shorts.py                 # top up, then the watchlist table
    python scripts/refresh_asic_shorts.py --days 400      # backfill a year of history
    python scripts/refresh_asic_shorts.py --market        # the whole market's most-shorted

One HTTP request per trading day on a cold cache and none on a warm one, so
running it daily is cheap and the first backfill is not. Nothing else in the
repo downloads these reports -- `claude_routes._shorts` reads the cache and
fetches only the single newest report -- so if the history looks thin, this is
the script that was not run.

ASIC publishes four business days in arrears. There is no way to make this
feed current; the table prints the report date so that is never in doubt.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.data.asic_shorts import (  # noqa: E402
    _business_days_back,
    fetch_report,
    history_frame,
    latest_report,
    normalise_code,
    short_trend,
)
from market_lab.watchlist import load_watchlist  # noqa: E402

ASX_WATCHLIST = Path(__file__).resolve().parent.parent / "config" / "asx_watchlist.csv"


def top_up(days: int) -> tuple[int, int]:
    """Download every trading day in the window that is not already cached."""
    session = requests.Session()
    day = _business_days_back(date.today(), 3)
    got = missing = 0
    for _ in range(days):
        if day.weekday() < 5:
            if fetch_report(day, session=session) is not None:
                got += 1
            else:
                missing += 1
        day -= timedelta(days=1)
    return got, missing


def watchlist_table() -> None:
    tickers = [t.ticker for t in load_watchlist(ASX_WATCHLIST)]
    print(f"\n{'ticker':<10} {'short%':>7} {'rank':>6} {'1w':>7} {'1m':>7} {'pctile':>7} {'n':>5}")
    print("-" * 54)
    rows = []
    for ticker in tickers:
        trend = short_trend(ticker, days=400)
        if trend is None:
            print(f"{ticker:<10} {'--':>7}   (nothing reported)")
            continue
        rows.append((trend.position.percent, ticker, trend))
    for _, ticker, t in sorted(rows, reverse=True):
        p = t.position

        def fmt(v, unit="pp"):
            return "--" if v is None else f"{v:+.2f}{unit}"

        pct = "--" if t.percentile is None else f"{t.percentile:.0f}"
        print(
            f"{ticker:<10} {p.percent:>6.2f}% {p.rank:>5}/{p.reported_products}"
            f" {fmt(t.change_1w):>7} {fmt(t.change_1m):>7} {pct:>7} {t.observations:>5}"
        )
    if rows:
        print(f"\nas at {rows[0][2].position.report_date}"
              f" ({rows[0][2].position.report_lag_days} business days stale -- ASIC reports in arrears)")


def market_table(limit: int) -> None:
    found = latest_report()
    if found is None:
        print("no report reachable")
        return
    day, df = found
    held = {normalise_code(t.ticker) for t in load_watchlist(ASX_WATCHLIST)}
    print(f"\nmost-shorted products, ASIC report {day} ({len(df)} reported)\n")
    for i, row in enumerate(df.nlargest(limit, "percent").itertuples(), start=1):
        mark = "  <-- watchlist" if row.code in held else ""
        print(f"  {i:>3}. {row.code:<6} {row.percent:>6.2f}%  {str(row.name)[:44]:<44}{mark}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=30,
                    help="calendar days back to top up (default 30; use ~400 to backfill a year)")
    ap.add_argument("--market", action="store_true", help="print the most-shorted products instead")
    ap.add_argument("--limit", type=int, default=25, help="rows for --market")
    ap.add_argument("--no-fetch", action="store_true", help="report from cache without downloading")
    args = ap.parse_args()

    if not args.no_fetch:
        got, missing = top_up(args.days)
        print(f"cache: {got} reports available in the last {args.days} days, {missing} dates with none")

    frame = history_frame()
    if frame.empty:
        print("cache is empty -- run without --no-fetch first")
        return 1
    print(f"history: {frame['report_date'].nunique()} report dates,"
          f" {frame['report_date'].min().date()} to {frame['report_date'].max().date()}")

    if args.market:
        market_table(args.limit)
    else:
        watchlist_table()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

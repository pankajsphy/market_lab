"""Seed config/watchlist.csv from the Moomoo account's own watchlist groups.

    uv run python scripts/sync_watchlist.py --list
    uv run python scripts/sync_watchlist.py --from-moomoo --group "AU Stocks" --dry-run
    uv run python scripts/sync_watchlist.py --from-moomoo --group "US" --group "metals and mining"

Opt-in, never automatic. `config/watchlist.csv` stays the source of truth for
what gets measured -- a sweep must not silently change scope because a group
was edited in the app. This only runs when asked, and `--dry-run` shows the
diff first.

Requires the OpenD gateway. Without it the script says so and changes nothing.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from market_lab.data.moomoo_extras import MoomooExtras
from market_lab.data.router import market_of
from market_lab.watchlist import DEFAULT_WATCHLIST, load_watchlist

# Moomoo codes are market-qualified ("US.AAPL", "AU.KCN"); the router and the
# watchlist file want the bare or .AX-suffixed spelling.
def _to_watchlist_ticker(code: str) -> str:
    if "." not in code:
        return code.upper()
    market, symbol = code.split(".", 1)
    market = market.upper()
    if market == "AU":
        return f"{symbol.upper()}.AX"
    return symbol.upper()


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list the account's watchlist groups and exit")
    parser.add_argument("--from-moomoo", action="store_true", help="pull groups into the watchlist file")
    parser.add_argument("--group", action="append", default=[], help="group name; repeatable (default: every custom group)")
    parser.add_argument("--replace", action="store_true",
                        help="replace the file's contents instead of merging into it")
    parser.add_argument("--dry-run", action="store_true", help="print what would change, write nothing")
    parser.add_argument("--path", default=None, help="watchlist CSV path")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=11111)
    args = parser.parse_args(argv)

    if not args.list and not args.from_moomoo:
        parser.error("nothing to do: pass --list or --from-moomoo")

    path = Path(args.path) if args.path else DEFAULT_WATCHLIST

    try:
        extras = MoomooExtras(host=args.host, port=args.port)
        extras.connect()
    except Exception as exc:
        print(f"OpenD gateway not reachable at {args.host}:{args.port} ({exc}).")
        print("Start OpenD and log in, or edit config/watchlist.csv by hand -- nothing was changed.")
        return 1

    try:
        groups = extras.get_watchlist_groups("ALL")

        if args.list:
            print(f"{len(groups)} groups (listing each one's contents is rate-limited to "
                  f"10 per 30s, so this pauses):")
            for _, row in groups.iterrows():
                try:
                    count = f"{len(extras.get_watchlist(row['group_name']))} securities"
                except Exception as exc:
                    count = f"unavailable: {exc}"
                print(f"  {row['group_type']:8} {row['group_name']:24} {count}")
            return 0

        wanted = args.group or groups[groups["group_type"] == "CUSTOM"]["group_name"].tolist()
        collected: dict[str, str] = {}
        for name in wanted:
            try:
                securities = extras.get_watchlist(name)
            except Exception as exc:
                print(f"  ! group {name!r}: {exc}")
                continue
            codes = securities["code"].tolist() if len(securities) else []
            print(f"  {name:24} {len(codes)} securities")
            for code in codes:
                collected.setdefault(_to_watchlist_ticker(code), name)
    finally:
        extras.close()

    if not collected:
        print("No securities found in the requested groups; nothing to write.")
        return 1

    existing = {w.ticker: w for w in load_watchlist(path)} if path.exists() and not args.replace else {}
    added = sorted(set(collected) - set(existing))
    kept = sorted(set(existing) - set(collected))

    print(f"\n{len(collected)} from Moomoo, {len(added)} new, {len(kept)} already in the file and not in these groups")
    if added:
        print("  new: " + ", ".join(added))
    if kept and not args.replace:
        print("  kept (merge mode): " + ", ".join(kept))

    if args.dry_run:
        print("\n--dry-run: nothing written.")
        return 0

    rows = []
    for ticker in sorted(set(collected) | set(existing)):
        entry = existing.get(ticker)
        rows.append({
            "ticker": ticker,
            "market": entry.market if entry else market_of(ticker),
            "name": entry.name if entry else "",
            "notes": entry.notes if entry else collected.get(ticker, ""),
        })

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["ticker", "market", "name", "notes"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"\nwrote {len(rows)} tickers to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

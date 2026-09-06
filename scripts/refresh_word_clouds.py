"""Daily batch: top up each watchlist ticker's word-cloud archive.

Run this on a schedule. The moomoo endpoints only return a recent window, so
chatter that is not captured while it is live is gone -- this job is what turns
the weekly cloud into real accumulated history instead of whatever the API
still remembers.

    uv run python scripts/refresh_word_clouds.py                # whole watchlist
    uv run python scripts/refresh_word_clouds.py --tickers ZIP.AX,LTR.AX
    uv run python scripts/refresh_word_clouds.py --limit 5      # smoke test

Deliberately **local**, not a cloud routine: the archive lives on this
machine's disk under `scripts/outputs/wordcloud/`, and a cloud agent's
checkout is thrown away after each run, so it could never accumulate anything.

Every ticker is independent -- one unreachable symbol must not cost the other
62 their day's chatter.
"""

from __future__ import annotations

import argparse
import sys
import time

from market_lab.data.word_cloud import archive_size, build_word_cloud
from market_lab.watchlist import load_watchlist


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickers", type=lambda s: [t.strip() for t in s.split(",") if t.strip()],
                        default=None, help="comma-separated; default is the watchlist")
    parser.add_argument("--limit", type=int, default=None, help="only the first N (smoke test)")
    parser.add_argument("--timeout", type=float, default=15.0, help="per-ticker fetch budget, seconds")
    args = parser.parse_args(argv)

    tickers = args.tickers or [t.ticker for t in load_watchlist()]
    if args.limit:
        tickers = tickers[: args.limit]

    print(f"refreshing word clouds for {len(tickers)} ticker(s)")
    started = time.time()
    gathered = unreachable = failed = 0

    for ticker in tickers:
        try:
            before = archive_size(ticker)
            cloud = build_word_cloud(ticker, "weekly", timeout=args.timeout, refresh=True)
            # The daily window is computed from the same archive the weekly
            # build just topped up, so it needs no second fetch.
            build_word_cloud(ticker, "daily", refresh=False)
            after = archive_size(ticker)

            if cloud.stale_sources:
                unreachable += 1
                print(f"  {ticker:10s} sources unreachable (archive holds {after})")
            else:
                gathered += 1
                top = ", ".join(t.term for t in cloud.terms[:5]) or "(no terms)"
                print(f"  {ticker:10s} +{after - before:3d} new, {after:4d} archived | {top}")
        except Exception as exc:  # one bad symbol must not end the run
            failed += 1
            print(f"  {ticker:10s} FAILED {type(exc).__name__}: {exc}", file=sys.stderr)

    print(
        f"\ndone in {time.time() - started:.0f}s -- "
        f"{gathered} gathered, {unreachable} unreachable, {failed} failed"
    )
    # Unreachable sources are an outage, not a bug in this job: exit 0 so a
    # scheduler doesn't mail about it nightly while moomoo is down.
    return 1 if failed and not gathered else 0


if __name__ == "__main__":
    raise SystemExit(main())

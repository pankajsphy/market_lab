"""Weekend batch entrypoint: run the full screener pipeline and persist the
ranked top-K to screener.db.

Usage:
    python scripts/run_screener.py
    python scripts/run_screener.py --universe-limit 20   # bounded smoke-test run
    python scripts/run_screener.py --top-k 30 --force-refresh-fundamentals

The Streamlit UI (screener/ui/app.py) reads from screener.db rather than
re-running this pipeline -- this script is the only thing that fetches/
scores, meant to run once per weekend (or on demand for a smoke test).
"""

from __future__ import annotations

import argparse
import sys

import pandas as pd

from market_lab.screener.db import ScreenerDB
from market_lab.screener.pipeline import run_screener, results_to_dataframe


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--universe-limit", type=int, default=None, help="only fetch/score the first N resolved tickers (bounded smoke-test run)")
    parser.add_argument("--top-k", type=int, default=20, help="how many ranked results to keep (default: 20)")
    parser.add_argument("--force-refresh-fundamentals", action="store_true", help="ignore the fundamentals cache TTL and refetch everything")
    parser.add_argument("--run-date", default=None, help="label to store this run under (default: today, UTC)")
    args = parser.parse_args(argv)

    run_date = args.run_date or pd.Timestamp.now(tz="UTC").date().isoformat()
    created_at = pd.Timestamp.now(tz="UTC").isoformat()

    print(f"Running screener for {run_date} (universe_limit={args.universe_limit}, top_k={args.top_k})...")
    results = run_screener(
        top_k=args.top_k,
        universe_limit=args.universe_limit,
        force_refresh_fundamentals=args.force_refresh_fundamentals,
    )

    if not results:
        print("No tickers passed the fundamental filters and scoring. Nothing to save.")
        return

    df = results_to_dataframe(results)
    db = ScreenerDB()
    db.save_run(run_date, df, created_at)

    print(f"\nSaved {len(df)} ranked results for {run_date} to {db.db_path}\n")
    header = f"{'ticker':<10} {'market':<8} {'score':>6} {'trend':<6} {'setups':>7} {'value area':<18} {'rsi':>6}"
    print(header)
    print("-" * len(header))
    for _, r in df.iterrows():
        print(
            f"{r['ticker']:<10} {r['market']:<8} {r['score']:>6.1f} {str(r['trend_bias'] or '-'):<6} "
            f"{r['n_active_long_levels']:>7} {str(r['value_area_position'] or '-'):<18} "
            f"{(r['rsi'] if pd.notna(r['rsi']) else 0):>6.1f}"
        )


if __name__ == "__main__":
    main()

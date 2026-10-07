"""Batch entrypoint: measure every setup on every watchlist ticker, per horizon,
and persist the results to probabilities.db.

    uv run python scripts/run_probability_sweep.py --limit 3
    uv run python scripts/run_probability_sweep.py --horizons swing,intraday
    uv run python scripts/run_probability_sweep.py --variants raw,pd_zone,trend_matrix
    uv run python scripts/run_probability_sweep.py --include-strategies --markdown outputs/

Shaped like `run_screener.py`: this script is the only thing that fetches and
measures, and everything else (the matrices, the skill, any UI) reads the DB.

Bars are fetched once per (ticker, horizon) and reused across every setup and
every variant measured on them -- 63 tickers over 2 horizons is 126 fetches,
not 126 x however many setups. A ticker that fails is recorded and the sweep
carries on; one dead symbol should not cost the other 62.
"""

from __future__ import annotations

import argparse
import sys

from market_lab.horizons import HORIZONS
from market_lab.probabilities.db import ProbabilityDB
from market_lab.probabilities.matrix import rank_setups, to_markdown
from market_lab.probabilities.sweep import (
    DEFAULT_HORIZONS,
    DEFAULT_VARIANTS,
    level_filter_for,
    run_sweep,
)
from market_lab.strategies.setups import filters


def _csv(value: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in value.split(",") if v.strip())


# Kept under their old names for anything importing them from here.
_level_filter = level_filter_for


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--horizons", type=_csv, default=DEFAULT_HORIZONS,
                        help=f"comma-separated; available: {', '.join(HORIZONS)}")
    parser.add_argument("--tickers", type=_csv, default=None, help="override the watchlist")
    parser.add_argument("--limit", type=int, default=None, help="only the first N tickers (smoke-test run)")
    parser.add_argument("--setups", type=_csv, default=None,
                        help="comma-separated registry keys (default: every setup valid for the horizon)")
    parser.add_argument("--variants", type=_csv, default=DEFAULT_VARIANTS,
                        help=f"raw plus any of: {', '.join(filters.FILTER_NAMES)}")
    parser.add_argument("--include-strategies", action="store_true",
                        help="also measure the 9 registered generic strategies, via probabilities.adapters")
    parser.add_argument("--exit-rule", default="fixed", help="fixed | alternative | breakeven | lockin")
    parser.add_argument("--stop-atr", type=float, default=1.0)
    parser.add_argument("--target-atr", type=float, default=1.0)
    parser.add_argument("--run-date", default=None, help="label to store this run under (default: today, UTC)")
    parser.add_argument("--db", default=None, help="probabilities.db path")
    parser.add_argument("--markdown", default=None, help="directory to write one matrix per horizon into")
    parser.add_argument("--timeout", type=float, default=30.0, help="per-fetch timeout, seconds")
    parser.add_argument("--ignore-quota", action="store_true",
                        help="run even when OpenD's remaining K-line quota looks too small")
    args = parser.parse_args(argv)

    for horizon_key in args.horizons:
        if horizon_key not in HORIZONS:
            parser.error(f"unknown horizon '{horizon_key}'. Available: {', '.join(HORIZONS)}")

    db = ProbabilityDB(args.db)
    try:
        result = run_sweep(
            horizons=args.horizons, variants=args.variants, tickers=args.tickers,
            limit=args.limit, setups=args.setups, include_strategies=args.include_strategies,
            exit_rule=args.exit_rule, stop_atr=args.stop_atr, target_atr=args.target_atr,
            run_date=args.run_date, db=db, timeout=args.timeout,
            ignore_quota=args.ignore_quota, on_progress=lambda m: print(f"  {m}", flush=True),
        )
    except ValueError as exc:   # an unknown horizon or variant, caught before any fetch
        parser.error(str(exc))
    if result.refused:
        print(f"  {result.refused}")
        return 1
    run_date = result.run_date

    print(f"\n{result.measured} measurements saved to {db.db_path}")
    if result.failures:
        print(f"{len(result.failures)} fetches failed:")
        for failure in result.failures:
            print(f"  - {failure}")

    rows = db.load_run(run_date)
    for horizon_key in args.horizons:
        for variant in args.variants:
            print()
            print(to_markdown(rows, horizon=horizon_key, variant=variant))

        ranked = rank_setups(rows, horizon=horizon_key)
        if not ranked.empty:
            print(f"\nPooled across tickers -- {horizon_key}:")
            print(ranked[["tickers", "entered", "win_rate", "win_rate_lb", "avg_r", "thin_sample"]]
                  .round(3).to_string())

    if args.markdown:
        from pathlib import Path

        out_dir = Path(args.markdown)
        out_dir.mkdir(parents=True, exist_ok=True)
        for horizon_key in args.horizons:
            for variant in args.variants:
                path = out_dir / f"probabilities_{horizon_key}_{variant}_{run_date}.md"
                path.write_text(to_markdown(rows, horizon=horizon_key, variant=variant) + "\n")
                print(f"wrote {path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

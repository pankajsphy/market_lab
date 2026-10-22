"""Build an immutable, provenance-tagged daily forecasting dataset snapshot.

Examples:
  uv run python scripts/build_forecast_dataset.py --watchlist-market AU --limit 5 --output-root scripts/outputs/forecast_datasets
  uv run python scripts/build_forecast_dataset.py --bars BHP.AX=/path/BHP.csv --adjustment-policy user_declared_adjusted --universe-policy manual_current_survivors --output-root scripts/outputs/forecast_datasets
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from market_lab.data.router import get_ohlcv_with_timeout
from market_lab.forecasting.direction.csv_io import load_bar_csv
from market_lab.forecasting.direction.dataset import build_daily_dataset
from market_lab.forecasting.direction.snapshots import save_snapshot
from market_lab.watchlist import load_watchlist


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bars", action="append", metavar="SYMBOL=CSV", help="reproducible offline CSV input")
    source.add_argument("--watchlist-market", choices=("AU", "US"), help="current watchlist for one market (survivor-selected pilot)")
    parser.add_argument("--limit", type=int, default=None, help="positive cap on watchlist names")
    parser.add_argument("--lookback-days", type=int, default=730)
    parser.add_argument("--adjustment-policy", help="explicit CSV adjustment policy; router path is recorded automatically")
    parser.add_argument("--universe-policy", help="explicit CSV universe-selection policy")
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if not 90 <= args.lookback_days <= 3650:
        parser.error("--lookback-days must be 90..3650")
    if args.bars:
        if not args.adjustment_policy or not args.universe_policy:
            parser.error("CSV snapshots require --adjustment-policy and --universe-policy")
        frames = dict(load_bar_csv(spec) for spec in args.bars)
        if len(frames) != len(args.bars):
            raise ValueError("duplicate CSV symbol")
        source_name = "csv"
        adjustment = args.adjustment_policy
        universe = args.universe_policy
    else:
        symbols = [entry.ticker for entry in load_watchlist() if entry.market == args.watchlist_market]
        if args.limit:
            symbols = symbols[:args.limit]
        if not symbols:
            raise ValueError(f"no watchlist symbols for {args.watchlist_market}")
        frames = {}
        for symbol in symbols:
            frame = get_ohlcv_with_timeout(symbol, ktype="daily", lookback_days=args.lookback_days, timeout_seconds=30)
            if frame is None or frame.empty:
                raise ValueError(f"{symbol}: no data (snapshot not written)")
            frames[symbol] = frame
        source_name = "market_lab_router"
        adjustment = "yfinance_auto_adjust_true" if args.watchlist_market == "AU" else "opend_as_served_unverified"
        universe = "current_watchlist_survivors"
    dataset = build_daily_dataset(frames)
    location = save_snapshot(frames, dataset, args.output_root,
                             source=source_name, adjustment_policy=adjustment,
                             universe_policy=universe)
    print(json.dumps({"snapshot_path": str(location), "symbols": sorted(frames),
                      "feature_rows": len(dataset.features), "label_rows": len(dataset.labels),
                      "source": source_name, "adjustment_policy": adjustment,
                      "universe_policy": universe}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

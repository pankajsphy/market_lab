"""Attach realized next-session outcomes to previously issued forecasts.

Offline/read-only data input; the only mutation is the supplied forecast DB.
    uv run python scripts/reconcile_direction_forecasts.py --db /path/forecasts.db --bars BHP.AX=/path/BHP.csv
"""
from __future__ import annotations

import argparse

from market_lab.forecasting.direction.csv_io import load_bar_csv
from market_lab.forecasting.direction.store import ForecastStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", action="append", required=True, metavar="SYMBOL=CSV")
    parser.add_argument("--db", required=True, help="SQLite forecast ledger")
    args = parser.parse_args(argv)
    frames = dict(load_bar_csv(spec) for spec in args.bars)
    if len(frames) != len(args.bars):
        raise ValueError("duplicate symbol in --bars")
    count = ForecastStore(args.db).reconcile(frames)
    print(f"{count} reconciled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Measure whether squeeze scores and conditions preceded squeeze-sized run-ups.

Reads the names in config/squeeze_universe.csv, brings each one's short
interest and daily short volume up to date (cached in the probabilities
database; a first run pages ~7 years of each and takes about an hour at the
measured 30-calls-per-30-seconds limit, later runs only fetch what is new),
pulls daily bars from yfinance (not OpenD, whose history quota counts
distinct symbols), and stores the per-band rates as `squeeze_stats`.

Two periods are measured: everything, and from 2023 -- so a result that only
exists because of the January 2021 meme squeeze shows up as such.

Usage: uv run python scripts/measure_squeeze.py [--no-volume] [--limit N] [--symbols A,B]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
UNIVERSE = ROOT / "config" / "squeeze_universe.csv"
OUTPUTS = ROOT / "scripts" / "outputs" / "squeeze"


def load_universe() -> list[str]:
    from market_lab.probabilities.squeeze import load_universe as load

    return load(UNIVERSE)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-volume", action="store_true", help="skip daily short volume (the slow part)")
    parser.add_argument("--no-fetch", action="store_true", help="measure from the cache only")
    parser.add_argument("--limit", type=int, help="first N names only")
    parser.add_argument("--symbols", help="comma-separated, instead of the universe file")
    args = parser.parse_args()

    from market_lab.probabilities.squeeze import run_measurement

    symbols = args.symbols.split(",") if args.symbols else load_universe()
    symbols = symbols[: args.limit] if args.limit else symbols
    out = run_measurement(symbols, fetch=not args.no_fetch, volume=not args.no_volume,
                          progress=lambda m: print(m, flush=True))
    if not out.get("observations"):
        print("no observations", out.get("failures"), file=sys.stderr)
        return 1
    obs, stats, skipped = out["frame"], out["stats"], out["failures"]
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    obs.to_csv(OUTPUTS / "observations.csv", index=False)

    print(f"\n{len(obs)} observations, {obs['symbol'].nunique()} names, "
          f"{obs['entry_date'].min()} to {obs['entry_date'].max()}; skipped {len(skipped)}: {', '.join(skipped[:8])}")
    table = pd.DataFrame([s.__dict__ | {"beats_base": s.beats_base} for s in stats])
    with pd.option_context("display.width", 200, "display.max_rows", 200):
        print(table[["period", "dimension", "band", "n", "hits", "rate", "lb", "base_rate", "tickers",
                     "mean_fwd_return", "thin", "beats_base"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

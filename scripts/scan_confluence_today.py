"""Which currently-active daily levels (from data/US_*_daily.csv) are still
untouched as of the most recent bar -- "live" entry opportunities in
`scanner.py`'s own sense.

By default only reports levels carrying a Fair Value Gap confluence (the
specific setup analyzed in verify_fvg_claim.py). Pass `--all` to instead
report every untouched core-setup level regardless of confluence (still
noting which ones happen to have it) -- useful since the backtest found a
real, if modest, edge across *all* daily core-setup trades (+0.08R, 94
trades) even though the FVG-confluence subset specifically was a wash.

Usage:
    python scripts/scan_confluence_today.py [--all] [csv_path ...]
    (defaults to every data/US_*_daily.csv present)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from market_lab.core.indicators import atr as compute_atr

from market_lab.scanning.io import load_ohlcv_csv
from market_lab.scanning.scanner import run_setups
from market_lab.strategies.vp_playbook.setups import fair_value_gap, price_action

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def scan_one(path: Path, *, confluence_only: bool) -> list[dict]:
    df = load_ohlcv_csv(path)
    atr = compute_atr(df, window=14)

    core_levels = run_setups(df, atr)
    fvg_levels = fair_value_gap.detect(df, atr)
    tolerance = 0.25 * atr.median()
    tagged = price_action.add_confluences(core_levels, fvg_levels, price_tolerance=tolerance)

    candidates = [lv for lv in tagged if "fair_value_gap" in lv.confluences] if confluence_only else tagged
    if not candidates:
        return []

    positions = {date: i for i, date in enumerate(df.index)}
    last_close = float(df["close"].iloc[-1])
    last_date = df.index[-1]

    rows = []
    for lv in candidates:
        start = positions.get(lv.timestamp)
        if start is None:
            continue
        touched = any(df["low"].iloc[j] <= lv.price <= df["high"].iloc[j] for j in range(start + 1, len(df)))
        if touched:
            continue
        rows.append({
            "symbol": path.stem.split("_")[1],
            "setup_kind": lv.setup_kind,
            "direction": lv.direction,
            "price": lv.price,
            "fvg": "yes" if "fair_value_gap" in lv.confluences else "",
            "created": lv.timestamp,
            "bars_ago": len(df) - 1 - start,
            "last_close": last_close,
            "last_date": last_date,
            "distance_pct": (last_close - lv.price) / lv.price * 100,
        })
    return rows


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    confluence_only = "--all" not in argv
    path_args = [a for a in argv if a != "--all"]
    paths = [Path(p) for p in path_args] if path_args else sorted(DATA_DIR.glob("US_*_daily.csv"))
    if not paths:
        raise SystemExit(f"no daily CSVs found in {DATA_DIR}")

    all_rows = []
    for path in paths:
        all_rows.extend(scan_one(path, confluence_only=confluence_only))

    if not all_rows:
        scope = "FVG-confluence" if confluence_only else "core-setup"
        print(f"No untouched {scope} levels active on any daily chart as of the latest bar.")
        return

    all_rows.sort(key=lambda r: abs(r["distance_pct"]))
    header = (
        f"{'symbol':<7} {'setup':<20} {'dir':<6} {'level':>10} {'last close':>11} "
        f"{'dist %':>8} {'fvg':<4} {'created':<12} {'bars ago':>9}"
    )
    print(header)
    print("-" * len(header))
    for r in all_rows:
        print(
            f"{r['symbol']:<7} {r['setup_kind']:<20} {r['direction']:<6} {r['price']:>10.2f} "
            f"{r['last_close']:>11.2f} {r['distance_pct']:>+7.2f}% {r['fvg']:<4} "
            f"{str(r['created'].date()):<12} {r['bars_ago']:>9}"
        )


if __name__ == "__main__":
    main()

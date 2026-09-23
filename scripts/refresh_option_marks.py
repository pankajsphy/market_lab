"""Archive today's option chains for the watched symbols.

The command-line door onto `market_lab.options.archive`; the browser's door is
`POST /api/options/sim/marks/refresh`. The fetching itself lives in the
package so both go through one implementation -- an archive written two
slightly different ways is one whose rows cannot be compared to each other.

Run it daily, after the US close:

    uv run python scripts/refresh_option_marks.py
    uv run python scripts/refresh_option_marks.py --symbols NFLX --expiries 2
    uv run python scripts/refresh_option_marks.py --status    # exit 1 if behind
    uv run python scripts/refresh_option_marks.py --gaps      # what is missing
    uv run python scripts/refresh_option_marks.py --export    # parquet copy

**Why this runs before anything reads it.** An option price not recorded on
the day is gone; the gateway serves only the present and no vendor here sells
the past. Every day this does not run is a day that cannot be recovered,
which is why it exists before the feature that consumes it.

The archive is idempotent per day, so a run that failed halfway can simply be
repeated.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.options.archive import refresh  # noqa: E402
from market_lab.options.marks_db import OptionMarksDB, export_parquet  # noqa: E402


def _print_status(db: OptionMarksDB) -> int:
    """Exit code carries the answer so a shell can branch without parsing:
    1 means "needs a run"."""
    state = db.status()
    if state.rows == 0:
        print("no option marks recorded yet")
    else:
        print(f"{state.rows} option marks across {state.symbols} symbols,"
              f" {state.first_day} to {state.last_day}"
              + (f" ({state.days_since_last}d ago)" if state.days_since_last else ""))
    return 1 if state.stale else 0


def _print_gaps(db: OptionMarksDB) -> int:
    gaps = db.gaps()
    if not gaps:
        print("no gaps -- every weekday since the first run is covered")
        return 0

    definite = [g for g in gaps if g.definite]
    for gap in gaps:
        span = gap.first if gap.first == gap.last else f"{gap.first}..{gap.last}"
        if gap.definite:
            print(f"  MISSING  {gap.symbol:6} {span}  ({gap.weekdays}d)"
                  f" -- other symbols recorded, so the run happened without it")
        else:
            print(f"  no run   {'':6} {span}  ({gap.weekdays} weekdays)"
                  f" -- some of these may be market holidays")
    # Only a symbol-level hole is unambiguous enough to fail on.
    return 1 if definite else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", help="comma-separated; defaults to config/option_watch.csv")
    parser.add_argument("--expiries", type=int, help="override how many expiries to keep")
    parser.add_argument("--db", help="archive path (defaults to the package's own)")
    parser.add_argument(
        "--status", action="store_true",
        help="print what the archive holds and exit 1 if it has fallen behind",
    )
    parser.add_argument(
        "--gaps", action="store_true",
        help="print the days the archive does not cover and exit 1 if a symbol dropped out",
    )
    parser.add_argument(
        "--export", action="store_true",
        help="write the archive out as parquet, one file per month, and exit",
    )
    args = parser.parse_args()

    db = OptionMarksDB(db_path=args.db)

    if args.status:
        return _print_status(db)
    if args.gaps:
        return _print_gaps(db)
    if args.export:
        written = export_parquet(db)
        for path in written:
            print(f"  wrote {path}")
        print("export up to date" if not written else f"exported {len(written)} month(s)")
        return 0

    symbols = [s.strip() for s in args.symbols.split(",")] if args.symbols else None
    result = refresh(symbols, args.expiries, db=db,
                     on_symbol=lambda s, n: print(f"  {s:8} {n:5} contracts", flush=True))

    # Exported in the same breath as the fetch. The failure mode this archive
    # actually has is someone forgetting to run something; a separate export
    # step to remember would recreate it exactly.
    exported = export_parquet(db)

    after = db.status()
    print(f"\narchived {result.rows} rows for {result.as_of}")
    print(f"  archive now holds {after.rows} rows across {after.symbols} symbols,"
          f" {after.first_day} to {after.last_day}")
    if exported:
        print(f"  exported {len(exported)} month(s) to {exported[0].parent}")
    if result.first_run:
        print("  (first run -- history starts today and cannot be backfilled)")
    for note in result.notes:
        print(f"  ! {note}")
    return 0 if result.rows else 1


if __name__ == "__main__":
    raise SystemExit(main())

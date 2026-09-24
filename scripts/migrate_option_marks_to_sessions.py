"""Re-date the option archive from local dates to US trading sessions.

**A one-off correction, kept because it explains a discontinuity.** The
archiver stamped rows with `dt.date.today()` on a Sydney machine. The US close
is 16:00 New York, which falls the next morning here, so every row was filed
under a session it did not come from -- a day ahead of the truth. Anyone
reading this archive later would get the wrong session for every price in it.

The correct date is recoverable because `recorded_at` was stored alongside
every row: the instant of the fetch determines which session's close the
quotes reflect. Nothing is guessed.

    uv run python scripts/migrate_option_marks_to_sessions.py           # dry run
    uv run python scripts/migrate_option_marks_to_sessions.py --apply

**Refuses rather than merges.** If two rows would land on the same
`(code, as_of)` the archive holds two different observations of one contract
in one session, and picking a winner silently is how data quietly disappears.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.data.us_sessions import session_of  # noqa: E402
from market_lab.options.marks_db import OptionMarksDB, export_parquet  # noqa: E402


def planned(db: OptionMarksDB) -> tuple[list[tuple[int, str, str]], list[str]]:
    """Rows needing a new date, and anything that blocks the move."""
    with db._get_conn() as conn:
        rows = conn.execute(
            "SELECT rowid, code, as_of, recorded_at FROM option_marks"
        ).fetchall()

    moves: list[tuple[int, str, str]] = []
    problems: list[str] = []
    targets: Counter = Counter()

    for row in rows:
        stamp = row["recorded_at"]
        if not stamp:
            problems.append(f"{row['code']} {row['as_of']}: no recorded_at to date it from")
            continue
        try:
            when = dt.datetime.fromisoformat(stamp)
        except ValueError:
            problems.append(f"{row['code']} {row['as_of']}: unreadable recorded_at {stamp!r}")
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)

        target = session_of(when).isoformat()
        targets[(row["code"], target)] += 1
        if target != row["as_of"]:
            moves.append((row["rowid"], row["as_of"], target))

    for (code, day), count in targets.items():
        if count > 1:
            problems.append(f"{code} would have {count} rows on {day} -- refusing to merge")

    return moves, problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", help="archive path (defaults to the package's own)")
    parser.add_argument("--apply", action="store_true", help="write the change")
    args = parser.parse_args()

    db = OptionMarksDB(db_path=args.db)
    moves, problems = planned(db)

    shifts = Counter((old, new) for _, old, new in moves)
    for (old, new), count in sorted(shifts.items()):
        print(f"  {old} -> {new}   {count} rows")
    if not moves:
        print("  every row already carries its trading session")
    for problem in problems:
        print(f"  ! {problem}")

    if problems:
        print("\nrefusing to migrate -- resolve the above first")
        return 1
    if not moves or not args.apply:
        print("\ndry run -- pass --apply to write" if moves else "")
        return 0

    db._backup()
    with db._get_conn() as conn:
        # Ascending, because every date moves backwards: a row can never land
        # on a date still occupied by one that has not moved yet.
        for rowid, _, new in sorted(moves, key=lambda m: m[1]):
            conn.execute("UPDATE option_marks SET as_of = ? WHERE rowid = ?", (new, rowid))

    # The export skips months whose row count matches, and a re-date changes
    # no counts -- so it has to be told.
    written = export_parquet(db, force=True)
    print(f"\nmigrated {len(moves)} rows; re-exported {len(written)} month(s)")
    print(f"  archive now {db.status()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

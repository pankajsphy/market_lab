"""Manual backup/restore for the Portfolio tab's SQLite database.

`PortfolioDB` already snapshots the database into `<db_dir>/backups/`
after every write (insert/update/delete of a trade, dividend, or cash
entry), keeping the most recent `max_backups` (default 50) -- this script
is for on-demand use on top of that: list what's there, take a snapshot
right now, or restore from one.

Usage:
    python scripts/portfolio_backup.py list
    python scripts/portfolio_backup.py backup-now
    python scripts/portfolio_backup.py restore <backup filename>
    python scripts/portfolio_backup.py restore latest
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.portfolio.db import PortfolioDB  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db-path", default=None, help="Defaults to the dashboard's own portfolio.db")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("list", help="List existing backups, oldest first")
    subparsers.add_parser("backup-now", help="Take a snapshot immediately")
    restore_parser = subparsers.add_parser("restore", help="Overwrite the live database with a backup")
    restore_parser.add_argument("backup", help="A filename from `list`, or 'latest'")

    args = parser.parse_args()
    db = PortfolioDB(db_path=args.db_path)

    if args.command == "list":
        backups = db.list_backups()
        if not backups:
            print("No backups yet.")
            return
        for path in backups:
            size_kb = path.stat().st_size / 1024
            print(f"{path.name}  ({size_kb:.1f} KB)")
        print(f"\n{len(backups)} backup(s) in {db.backup_dir}")

    elif args.command == "backup-now":
        dest = db._backup()  # noqa: SLF001 -- this script's whole point is to call it on demand
        if dest is None:
            print("Nothing to back up -- no database file exists yet.")
        else:
            print(f"Backed up to {dest}")

    elif args.command == "restore":
        backups = db.list_backups()
        if not backups:
            print("No backups to restore from.", file=sys.stderr)
            sys.exit(1)
        if args.backup == "latest":
            target = backups[-1]
        else:
            target = db.backup_dir / args.backup
        try:
            db.restore_backup(target)
        except (FileNotFoundError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"Restored from {target.name} (the pre-restore state was itself backed up first).")


if __name__ == "__main__":
    main()

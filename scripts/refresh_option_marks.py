"""Archive today's option chains for the watched symbols.

**The only thing in the repo that downloads option chains and writes them.**
Reads are cache-only, the way `refresh_asic_shorts.py` and the shorts routes
already split the job -- a page render must never be able to turn into
hundreds of gateway calls.

Run it daily, after the US close:

    uv run python scripts/refresh_option_marks.py
    uv run python scripts/refresh_option_marks.py --symbols NFLX --expiries 2

**Why this runs before anything reads it.** An option price not recorded on
the day is gone; the gateway serves only the present and no vendor here sells
the past. Every day this does not run is a day that cannot be recovered,
which is why it exists before the feature that consumes it.

The archive is idempotent per day, so a run that failed halfway can simply be
repeated.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.data.moomoo_limits import is_rate_limited, limiter  # noqa: E402
from market_lab.options.marks_db import OptionMarksDB, rows_from_chain  # noqa: E402

WATCH_FILE = Path(__file__).resolve().parent.parent / "config" / "option_watch.csv"

# No measured budget exists for the option endpoints -- only the watchlist
# (10/30s) and historical candlesticks (60/30s) have been observed refusing.
# This uses the conservative shared default rather than inventing a number.
_LIMITER = limiter("options")


def load_watch(path: Path = WATCH_FILE) -> list[tuple[str, int]]:
    if not path.exists():
        return []
    out: list[tuple[str, int]] = []
    with path.open() as handle:
        for row in csv.DictReader(line for line in handle if not line.startswith("#")):
            symbol = (row.get("symbol") or "").strip().upper()
            if symbol:
                out.append((symbol, int(row.get("expiries") or 2)))
    return out


def _call(fn, *args, **kwargs):
    """One gateway call, paced, retried once if the gateway says we are fast."""
    _LIMITER.acquire()
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        if not is_rate_limited(exc):
            raise
        _LIMITER.forget()
        _LIMITER.acquire()
        return fn(*args, **kwargs)


def held_expiries() -> dict[str, set[str]]:
    """Expiries that an open paper position depends on, by symbol.

    The watchlist keeps the nearest few expiries, which is the right default
    for building a surface. But a position opened on a longer-dated contract
    would then never be marked -- it would sit at its entry price forever
    while every other position moved, and nothing on screen would say why.
    So whatever is actually held is archived too, however far out it is.
    """
    try:
        from market_lab.options.paper_db import PaperDB
        from market_lab.portfolio.contracts import parse_option_symbol
    except Exception:
        return {}

    wanted: dict[str, set[str]] = {}
    try:
        for position in PaperDB().positions(status="open"):
            for leg in position["legs"]:
                contract = parse_option_symbol(str(leg["code"]).split(".", 1)[-1])
                if contract is not None:
                    wanted.setdefault(position["symbol"], set()).add(
                        contract.expiry.isoformat()
                    )
    except Exception:
        return {}
    return wanted


def archive_symbol(ctx, db: OptionMarksDB, symbol: str, keep: int,
                   *, as_of: dt.date, also: set[str] | None = None) -> tuple[int, list[str]]:
    from market_lab.data.moomoo_options import chain, expirations

    notes: list[str] = []
    code = f"US.{symbol}"

    dates = _call(expirations, ctx, code)
    if not dates:
        return 0, [f"{symbol}: no listed expiries"]

    # The spot every Greek in this batch was computed against, captured once
    # per symbol rather than per expiry so the whole day's rows agree.
    ret, spot_frame = _call(ctx.get_market_snapshot, [code])
    spot = float(spot_frame.iloc[0]["last_price"]) if ret == 0 and len(spot_frame) else None
    if spot is None:
        notes.append(f"{symbol}: no spot -- rows recorded without one, and cannot be revalued")

    # The nearest few, plus anything a paper position depends on.
    chosen = list(dates[:keep])
    for extra in sorted(also or set()):
        if extra in dates and extra not in chosen:
            chosen.append(extra)
            notes.append(f"{symbol} {extra}: archived because a paper position holds it")

    written = 0
    for expiry in chosen:
        try:
            frame = _call(chain, ctx, code, expiry)
        except Exception as exc:
            notes.append(f"{symbol} {expiry}: {exc}")
            continue
        if frame is None or frame.empty:
            continue
        written += db.record(rows_from_chain(frame, symbol=symbol, spot=spot), as_of=as_of)
    return written, notes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", help="comma-separated; defaults to config/option_watch.csv")
    parser.add_argument("--expiries", type=int, help="override how many expiries to keep")
    parser.add_argument("--db", help="archive path (defaults to the package's own)")
    parser.add_argument(
        "--status", action="store_true",
        help="print what the archive holds and exit 1 if it has fallen behind",
    )
    args = parser.parse_args()

    if args.status:
        # Exit code carries the answer so a shell can branch on it without
        # parsing anything: 1 means "needs a run".
        state = OptionMarksDB(db_path=args.db).status()
        if state.rows == 0:
            print("no option marks recorded yet")
        else:
            print(f"{state.rows} option marks across {state.symbols} symbols,"
                  f" {state.first_day} to {state.last_day}"
                  + (f" ({state.days_since_last}d ago)" if state.days_since_last else ""))
        return 1 if state.stale else 0

    watch = ([(s.strip().upper(), args.expiries or 2) for s in args.symbols.split(",")]
             if args.symbols else load_watch())
    if args.expiries:
        watch = [(s, args.expiries) for s, _ in watch]
    if not watch:
        print("nothing to archive -- add symbols to config/option_watch.csv")
        return 1

    from moomoo import OpenQuoteContext

    db = OptionMarksDB(db_path=args.db)
    today = dt.date.today()
    before = db.status()

    # A paper position on a contract outside the watchlist window would
    # otherwise never be marked. Its symbol is added to the run if missing.
    held = held_expiries()
    watched = {s for s, _ in watch}
    for symbol in held:
        if symbol not in watched:
            watch.append((symbol, 1))

    ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
    total, notes = 0, []
    try:
        for symbol, keep in watch:
            try:
                written, said = archive_symbol(ctx, db, symbol, keep, as_of=today,
                                               also=held.get(symbol))
            except Exception as exc:
                notes.append(f"{symbol}: {exc}")
                continue
            total += written
            notes.extend(said)
            print(f"  {symbol:8} {written:5} contracts", flush=True)
    finally:
        ctx.close()

    after = db.status(today=today)
    print(f"\narchived {total} rows for {today}")
    print(f"  archive now holds {after.rows} rows across {after.symbols} symbols,"
          f" {after.first_day} to {after.last_day}")
    if before.rows == 0:
        print("  (first run -- history starts today and cannot be backfilled)")
    for note in notes:
        print(f"  ! {note}")
    return 0 if total else 1


if __name__ == "__main__":
    raise SystemExit(main())

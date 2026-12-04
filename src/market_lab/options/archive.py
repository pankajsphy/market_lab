"""Fetching today's option chains and writing them to the archive.

**The engine, with two doors onto it**: `scripts/refresh_option_marks.py` for
cron and the shell, `POST /api/options/sim/marks/refresh` for the browser.
They must stay one implementation -- an archive written two slightly different
ways is an archive whose rows cannot be compared to each other, and nothing
would say which door produced which row. This is the same split
`run_screener.py` and `screener_routes` already use.

**This is the only code in the repo that downloads option chains.** Every read
path is cache-only, so no page render can turn into hundreds of gateway calls
-- the lesson `_option_holdings` learned by tripping the candlestick limit.

**Why it runs before anything consumes it.** An option price not recorded on
the day is gone. The gateway serves only the present and no vendor here sells
the past, so every day this does not run is a hole that cannot be filled
later.
"""

from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

from market_lab.data.moomoo_limits import is_rate_limited, limiter
from market_lab.data.us_sessions import last_session
from market_lab.options.marks_db import OptionMarksDB, rows_from_chain

WATCH_FILE = Path(__file__).resolve().parents[3] / "config" / "option_watch.csv"

# No measured budget exists for the option endpoints -- only the watchlist
# (10/30s) and historical candlesticks (60/30s) have been observed refusing.
# This uses the conservative shared default rather than inventing a number.
_LIMITER = limiter("options")

# How many expiries a symbol keeps when the watch file does not say.
DEFAULT_EXPIRIES = 2


@dataclass
class RefreshResult:
    """What one run did, in enough detail to explain a disappointing number."""

    as_of: str
    rows: int
    by_symbol: dict[str, int] = field(default_factory=dict)
    # Anything that went wrong or is worth knowing, in words. A run that
    # half-worked is the common case and the count alone would hide it.
    notes: list[str] = field(default_factory=list)
    first_run: bool = False

    def as_dict(self) -> dict:
        return {
            "as_of": self.as_of,
            "rows": self.rows,
            "by_symbol": self.by_symbol,
            "notes": self.notes,
            "first_run": self.first_run,
        }


def load_watch(path: Path = WATCH_FILE) -> list[tuple[str, int]]:
    """The watched symbols and how many expiries each keeps."""
    if not path.exists():
        return []
    out: list[tuple[str, int]] = []
    with path.open() as handle:
        # Comments are stripped *before* the reader sees them, or the first
        # `#` line becomes the header row and every field comes back None.
        rows = csv.DictReader(line for line in handle if not line.startswith("#"))
        for row in rows:
            symbol = (row.get("symbol") or "").strip().upper()
            if not symbol:
                continue
            try:
                keep = int(row.get("expiries") or DEFAULT_EXPIRIES)
            except ValueError:
                keep = DEFAULT_EXPIRIES
            out.append((symbol, max(1, keep)))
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
    """Expiries an open paper position depends on, by symbol.

    The watchlist keeps the nearest few expiries, which is right for building
    a surface. But a position opened on a longer-dated contract would then
    never be marked -- it would sit at its entry price forever while every
    other position moved, and nothing on screen would say why. So whatever is
    actually held is archived too, however far out it is.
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


def plan(symbols: list[str] | None = None, expiries: int | None = None,
         *, watch_file: Path = WATCH_FILE) -> tuple[list[tuple[str, int]], dict[str, set[str]]]:
    """What a run would fetch: the watch list, widened by what is held.

    Separated from the fetching so a caller can show it, and so the tests can
    check the widening without a gateway.
    """
    watch = ([(s.strip().upper(), expiries or DEFAULT_EXPIRIES) for s in symbols]
             if symbols else load_watch(watch_file))
    if expiries:
        watch = [(s, expiries) for s, _ in watch]

    # A paper position on a contract outside the watchlist window would
    # otherwise never be marked. Its symbol joins the run if it is missing.
    held = held_expiries()
    watched = {s for s, _ in watch}
    for symbol in held:
        if symbol not in watched:
            watch.append((symbol, 1))
    return watch, held


def refresh(symbols: list[str] | None = None, expiries: int | None = None,
            *, db: OptionMarksDB | None = None, as_of: dt.date | None = None,
            open_context=None, on_symbol=None) -> RefreshResult:
    """Fetch and archive one day's chains.

    `open_context` is injectable so the tests can drive the whole loop without
    a gateway -- `tests/conftest.py` makes a real connection impossible, and a
    function that can only be exercised through a live socket is a function
    that is never exercised.

    **One symbol's failure does not end the run.** Each is caught and recorded
    as a note, because a gateway that refuses one ticker will usually serve
    the rest, and losing four symbols' history to one bad response is the
    expensive outcome.
    """
    db = db or OptionMarksDB()
    # The session these quotes belong to, not the local calendar date. This
    # machine is in Sydney, where the US close falls the following morning, so
    # `date.today()` named a session the rows did not come from.
    today = as_of or last_session()
    watch, held = plan(symbols, expiries)

    result = RefreshResult(as_of=today.isoformat(), rows=0,
                           first_run=db.status(today=today).rows == 0)
    if not watch:
        result.notes.append(
            f"nothing to archive -- add symbols to {WATCH_FILE.name}")
        return result

    if open_context is None:
        from moomoo import OpenQuoteContext

        def open_context():
            from market_lab.data.gateway import quote_endpoint

            host, port = quote_endpoint()
            return OpenQuoteContext(host=host, port=port)

    ctx = open_context()
    try:
        for symbol, keep in watch:
            try:
                written, said = archive_symbol(ctx, db, symbol, keep, as_of=today,
                                               also=held.get(symbol))
            except Exception as exc:
                result.notes.append(f"{symbol}: {exc}")
                continue
            result.rows += written
            result.by_symbol[symbol] = written
            result.notes.extend(said)
            if on_symbol is not None:
                on_symbol(symbol, written)
    finally:
        try:
            ctx.close()
        except Exception:
            pass

    return result

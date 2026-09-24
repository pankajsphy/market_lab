"""A daily archive of option chains.

**This is the one component in the simulator whose value is a function of
calendar time.** Everything else can be built in any month and works the same.
An option price that was not recorded on the day cannot be bought back
afterwards at any price -- no vendor here sells it, and the gateway serves
only the current state. So this runs before anything reads it.

**Whole chains for a watched symbol, not just contracts we happen to trade.**
Archiving only what a paper position holds would build a biased sample -- the
strikes we liked, on the days we were interested, with nothing to compare
them against. A chain is one extra gateway call and gives a surface rather
than a point.

`PRIMARY KEY (code, as_of)` with `INSERT OR REPLACE` makes re-running a day
idempotent, so a refresh that half-finished can simply be run again.

**The underlying spot is recorded in the same breath as the chain.** Without
it the archive cannot be revalued or checked later -- every Greek, every
implied vol and every moneyness question needs the spot those numbers were
computed against, and `moomoo_options.chain` does not return it.
"""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from market_lab.data.us_sessions import last_session

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "option_marks.db"

# Backed up on write, unlike the annotations and card databases. The repo's
# test is whether the data is regenerable: UI state can be rebuilt, and a
# lost day of option prices cannot be recovered from anywhere.
_MAX_BACKUPS = 20

_COLUMNS = (
    "code", "as_of", "symbol", "expiry", "right", "strike",
    "bid", "ask", "last_price", "prev_close",
    "iv", "delta", "gamma", "vega", "theta", "rho",
    "open_interest", "volume", "underlying_spot",
)


@dataclass(frozen=True)
class ArchiveStatus:
    """What the archive holds, and whether it has stopped being fed."""

    rows: int
    symbols: int
    first_day: str | None
    last_day: str | None
    days_since_last: int | None

    @property
    def stale(self) -> bool:
        """More than a few days without a mark.

        Reported rather than inferred by a caller: a silent stop is the
        failure mode this archive is most exposed to, and it is invisible
        until someone goes looking a year later.
        """
        return self.days_since_last is None or self.days_since_last > 4


class OptionMarksDB:
    def __init__(self, db_path: str | None = None, max_backups: int = _MAX_BACKUPS):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.db_path.parent / "backups"
        self.max_backups = max_backups
        self._backup_seq = 0
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS option_marks (
                    code TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    right TEXT NOT NULL,
                    strike REAL NOT NULL,
                    bid REAL, ask REAL, last_price REAL, prev_close REAL,
                    iv REAL, delta REAL, gamma REAL, vega REAL, theta REAL, rho REAL,
                    open_interest REAL, volume REAL,
                    -- The spot these numbers were computed against. Without
                    -- it nothing here can be revalued or verified later.
                    underlying_spot REAL,
                    recorded_at TEXT NOT NULL,
                    PRIMARY KEY (code, as_of)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_marks_symbol_day"
                " ON option_marks(symbol, as_of)"
            )

    def _backup(self) -> Path | None:
        if not self.db_path.exists():
            return None
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._backup_seq += 1
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = self.backup_dir / f"option_marks_{stamp}_{self._backup_seq:06d}.db"
        shutil.copy2(self.db_path, dest)
        existing = sorted(self.backup_dir.glob("option_marks_*.db"))
        for stale in existing[: max(0, len(existing) - self.max_backups)]:
            stale.unlink()
        return dest

    def record(self, rows: list[dict], *, as_of: dt.date | None = None) -> int:
        """Write one day's marks. Re-running a day replaces it, never doubles it."""
        if not rows:
            return 0
        day = (as_of or dt.date.today()).isoformat()
        now = dt.datetime.now(dt.timezone.utc).isoformat()

        payload = [
            tuple([r.get(c) if c != "as_of" else day for c in _COLUMNS] + [now])
            for r in rows
        ]
        placeholders = ", ".join("?" * (len(_COLUMNS) + 1))
        with self._get_conn() as conn:
            conn.executemany(
                f"INSERT OR REPLACE INTO option_marks ({', '.join(_COLUMNS)}, recorded_at)"
                f" VALUES ({placeholders})",
                payload,
            )
        self._backup()
        return len(payload)

    def marks_for(self, code: str) -> pd.DataFrame:
        """Every recorded mark for one contract, oldest first.

        This is what makes a paper position's history a *view* rather than
        something separately stored: a position opened today has a mark
        series going back to whenever archiving started.
        """
        with self._get_conn() as conn:
            return pd.read_sql_query(
                "SELECT * FROM option_marks WHERE code = ? ORDER BY as_of",
                conn, params=(code,),
            )

    def chain_on(self, symbol: str, as_of: str) -> pd.DataFrame:
        with self._get_conn() as conn:
            return pd.read_sql_query(
                "SELECT * FROM option_marks WHERE symbol = ? AND as_of = ?"
                " ORDER BY expiry, right, strike",
                conn, params=(symbol.upper(), as_of),
            )

    def days(self) -> dict[str, set[str]]:
        """Which symbols were recorded on each archived day."""
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT as_of, symbol FROM option_marks GROUP BY as_of, symbol"
            ).fetchall()
        out: dict[str, set[str]] = {}
        for row in rows:
            out.setdefault(row["as_of"], set()).add(row["symbol"])
        return out

    def gaps(self, *, today: dt.date | None = None) -> list[Gap]:
        """Stretches the archive does not cover, most recent first.

        **Two kinds, and the distinction is the whole point.** A weekday on
        which *nothing* was recorded is ambiguous: this repo has no trading
        calendar (it tolerates holidays everywhere rather than enumerating
        them), so a missed run and Thanksgiving look identical. Those are
        reported with `definite=False`.

        A symbol missing on a day when other symbols *were* recorded is not
        ambiguous -- the run happened and that one ticker fell out of it.
        That is the failure this is really for, because it is otherwise
        completely silent: the status line stays green, the row count keeps
        rising, and one name quietly stops having a history.

        The trailing gap to today counts too. An archive that stopped three
        weeks ago is the case worth shouting about.
        """
        by_day = self.days()
        if not by_day:
            return []

        recorded = sorted(dt.date.fromisoformat(d) for d in by_day)
        # The latest session that has actually closed -- not the local date,
        # which in Sydney is a day ahead of the session being archived and
        # would report a current archive as one day behind, every morning.
        now = today or last_session()
        out: list[Gap] = []

        # Days where the run did not happen at all.
        missing: list[dt.date] = []
        for earlier, later in zip(recorded, recorded[1:]):
            missing.extend(_weekdays_between(earlier, later))
        missing.extend(_weekdays_between(recorded[-1], now + dt.timedelta(days=1)))
        for first, last in _runs(missing):
            out.append(Gap(first=first.isoformat(), last=last.isoformat(),
                           weekdays=len(_weekdays_between(
                               first - dt.timedelta(days=1), last + dt.timedelta(days=1))),
                           definite=False))

        # Days where the run happened but a symbol was not in it.
        everyone = {s for symbols in by_day.values() for s in symbols}
        for symbol in sorted(everyone):
            absent = [day for day in recorded
                      if symbol not in by_day[day.isoformat()]]
            for first, last in _runs(absent):
                out.append(Gap(first=first.isoformat(), last=last.isoformat(),
                               weekdays=len([d for d in absent if first <= d <= last]),
                               definite=True, symbol=symbol))

        return sorted(out, key=lambda g: g.last, reverse=True)

    def status(self, *, today: dt.date | None = None) -> ArchiveStatus:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS rows, COUNT(DISTINCT symbol) AS symbols,"
                " MIN(as_of) AS first_day, MAX(as_of) AS last_day FROM option_marks"
            ).fetchone()

        last = row["last_day"]
        gap = None
        if last:
            try:
                gap = ((today or last_session()) - dt.date.fromisoformat(last)).days
            except ValueError:
                gap = None
        return ArchiveStatus(
            rows=int(row["rows"] or 0),
            symbols=int(row["symbols"] or 0),
            first_day=last and row["first_day"],
            last_day=last,
            days_since_last=gap,
        )


@dataclass(frozen=True)
class Gap:
    """One stretch the archive does not cover, and how sure we are it matters."""

    first: str
    last: str
    weekdays: int
    # True when other symbols *were* recorded on those days, which rules out
    # a market holiday and means this symbol alone stopped being fetched.
    definite: bool
    symbol: str | None = None


def _weekdays_between(start: dt.date, end: dt.date) -> list[dt.date]:
    """Every Monday-to-Friday strictly between two dates."""
    out, day = [], start + dt.timedelta(days=1)
    while day < end:
        if day.weekday() < 5:
            out.append(day)
        day += dt.timedelta(days=1)
    return out


def _runs(days: list[dt.date]) -> list[tuple[dt.date, dt.date]]:
    """Consecutive days collapsed into (first, last) stretches."""
    out: list[tuple[dt.date, dt.date]] = []
    for day in days:
        if out and (day - out[-1][1]).days <= 3:   # Friday to Monday is 3
            out[-1] = (out[-1][0], day)
        else:
            out.append((day, day))
    return out


def rows_from_chain(frame: pd.DataFrame, *, symbol: str, spot: float | None) -> list[dict]:
    """A `moomoo_options.chain` frame as archive rows.

    Field names are translated here rather than at the database, so the
    archive's own schema does not inherit the vendor's naming and stays
    readable a year from now.
    """
    from market_lab.portfolio.contracts import parse_option_symbol

    out: list[dict] = []
    for r in frame.to_dict("records"):
        code = str(r.get("code", ""))
        contract = parse_option_symbol(code.split(".", 1)[-1])
        if contract is None:
            continue
        iv = r.get("option_implied_volatility")
        out.append({
            "code": code, "symbol": symbol.upper(),
            "expiry": contract.expiry.isoformat(), "right": contract.right,
            "strike": contract.strike,
            "bid": r.get("bid_price"), "ask": r.get("ask_price"),
            "last_price": r.get("last_price"), "prev_close": r.get("prev_close_price"),
            # Stored as the vendor reports it -- a percent. The decimal
            # conversion belongs at the model boundary, not in the archive,
            # so a future reader sees exactly what the feed said.
            "iv": iv,
            "delta": r.get("option_delta"), "gamma": r.get("option_gamma"),
            "vega": r.get("option_vega"), "theta": r.get("option_theta"),
            "rho": r.get("option_rho"),
            "open_interest": r.get("option_open_interest"), "volume": r.get("volume"),
            "underlying_spot": spot,
        })
    return out


DEFAULT_EXPORT_DIR = DEFAULT_DB_PATH.parent / "export"


def export_parquet(db: "OptionMarksDB", *, out_dir: Path | str | None = None,
                   force: bool = False) -> list[Path]:
    """Write the archive out as parquet, one file per calendar month.

    **Not a backup of the database -- a copy of the data in a format that
    outlives it.** The sqlite file is the working store and already has a
    backup ring. This exists so the archive can be read by anything that
    speaks parquet, without locking the database a daily writer needs, and so
    the history survives a schema change or a corrupt page.

    **By month, because the archive is append-only in time.** A finished
    month never changes again, so its file can be copied off, checksummed, or
    archived independently and will still match. The current month is the
    only one a re-run can alter. Files are rewritten rather than appended --
    parquet has no cheap append, and at a few thousand rows a day rewriting
    the current month costs milliseconds.

    **The newest month is always rewritten, never skipped on row count.**
    Re-archiving a session overwrites its rows in place, which changes their
    contents and not how many there are -- so the count check cannot see it.
    Observed: a second run of the day left the parquet holding the earlier
    fetch's prices while the database held the later one, silently. Only
    months older than the newest are eligible to be skipped, and those cannot
    change without a migration, which passes `force`.

    Returns the files written. Months already on disk and unchanged in row
    count are skipped, so a daily call does one month's work, not the
    archive's. `force` rewrites regardless -- needed by anything that changes
    rows without changing how many there are, which the skip check cannot
    see. Re-dating the archive to trading sessions was exactly that.
    """
    import pandas as pd

    directory = Path(out_dir) if out_dir else DEFAULT_EXPORT_DIR
    directory.mkdir(parents=True, exist_ok=True)

    with db._get_conn() as conn:
        counts = conn.execute(
            "SELECT substr(as_of, 1, 7) AS month, COUNT(*) AS rows"
            " FROM option_marks GROUP BY month ORDER BY month"
        ).fetchall()

        written: list[Path] = []
        newest = counts[-1]["month"] if counts else None   # ordered by month
        for row in counts:
            month, rows = row["month"], int(row["rows"])
            path = directory / f"option_marks_{month}.parquet"
            # An older month whose row count matches is identical by
            # construction: nothing writes to a past month except a migration,
            # and a migration passes `force`. The newest month is exempt --
            # re-archiving a session rewrites rows in place, which the count
            # cannot detect.
            skippable = not force and month != newest
            if skippable and path.exists() and _parquet_rows(path) == rows:
                continue
            frame = pd.read_sql_query(
                "SELECT * FROM option_marks WHERE substr(as_of, 1, 7) = ?"
                " ORDER BY as_of, symbol, expiry, right, strike",
                conn, params=(month,),
            )
            frame.to_parquet(path, index=False)
            written.append(path)

    return written


def _parquet_rows(path: Path) -> int:
    """Row count from the file's footer -- no need to read the data."""
    try:
        import pyarrow.parquet as pq

        return pq.ParquetFile(path).metadata.num_rows
    except Exception:
        return -1

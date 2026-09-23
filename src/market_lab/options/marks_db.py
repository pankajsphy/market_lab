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
                gap = ((today or dt.date.today()) - dt.date.fromisoformat(last)).days
            except ValueError:
                gap = None
        return ArchiveStatus(
            rows=int(row["rows"] or 0),
            symbols=int(row["symbols"] or 0),
            first_day=last and row["first_day"],
            last_day=last,
            days_since_last=gap,
        )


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

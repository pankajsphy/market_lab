"""Hypothetical option positions, marked against the chain archive.

**A separate database from the real ledger, and not for tidiness.**
`PortfolioDB._backup()` snapshots the entire real file into a 50-slot ring
after every write. A flag on the ledger would mean every hypothetical trade
churned the backups protecting actual financial records, and would leave
`replay_ticker`, `compute_holdings`, the currency totals and the broker
reconciliation each needing to learn a filter -- where one missed filter
reports paper money as real.

**There is no marks table.** A position's history is a *view* over
`marks_db`, resolved by `(code, as_of)`. That costs nothing to store, cannot
drift out of agreement with the archive, and -- the part that matters -- a
position opened today already has a mark series going back to whenever
archiving started, rather than beginning from the moment someone thought to
open it.

**Assumptions are frozen at open.** Spot, the rate and its source, and the
volatility basis are written down when the position is created, so any past
mark can be reproduced exactly. That is the difference between a record that
is evidence and one that is an anecdote.
"""

from __future__ import annotations

import datetime as dt
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from market_lab.portfolio.contracts import (
    STANDARD_OPTION_MULTIPLIER,
    parse_option_symbol,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "paper.db"

# Backed up on write. A hypothetical position is not real money, but it is a
# record of a decision made at a particular moment, and re-creating one after
# the fact would mean re-creating the prices it was opened at -- which the
# archive may or may not still hold.
_MAX_BACKUPS = 20


@dataclass(frozen=True)
class PaperMark:
    as_of: str
    value: float
    pnl: float
    underlying_spot: float | None
    complete: bool          # False when some leg had no mark that day


class PaperDB:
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
                CREATE TABLE IF NOT EXISTS paper_positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    opened_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    closed_at TEXT,
                    note TEXT,
                    -- Frozen at open so any past mark reproduces exactly.
                    spot_at_open REAL,
                    rate_at_open REAL,
                    rate_source TEXT,
                    net_cost REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS paper_legs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    position_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    code TEXT NOT NULL,
                    quantity REAL NOT NULL,
                    multiplier INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_price_basis TEXT,
                    entry_iv REAL,
                    FOREIGN KEY (position_id) REFERENCES paper_positions(id)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_paper_legs_position"
                " ON paper_legs(position_id)"
            )

    def _backup(self) -> None:
        if not self.db_path.exists():
            return
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._backup_seq += 1
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(self.db_path, self.backup_dir / f"paper_{stamp}_{self._backup_seq:06d}.db")
        existing = sorted(self.backup_dir.glob("paper_*.db"))
        for stale in existing[: max(0, len(existing) - self.max_backups)]:
            stale.unlink()

    # ------------------------------------------------------------- writing
    def open_position(self, *, name: str, symbol: str, legs: list[dict],
                      net_cost: float, spot: float | None = None,
                      rate: float | None = None, rate_source: str = "",
                      note: str | None = None, opened_at: str | None = None) -> int:
        if not legs:
            raise ValueError("a position needs at least one leg")

        from market_lab.portfolio.currency import currency_of

        when = opened_at or dt.date.today().isoformat()
        with self._get_conn() as conn:
            cursor = conn.execute(
                "INSERT INTO paper_positions"
                " (name, symbol, currency, opened_at, status, note,"
                "  spot_at_open, rate_at_open, rate_source, net_cost)"
                " VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)",
                (name, symbol.upper(), currency_of(symbol), when, note,
                 spot, rate, rate_source, net_cost),
            )
            position_id = int(cursor.lastrowid)
            conn.executemany(
                "INSERT INTO paper_legs"
                " (position_id, kind, code, quantity, multiplier,"
                "  entry_price, entry_price_basis, entry_iv)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(position_id, leg.get("kind", "option"), leg["code"], leg["quantity"],
                  int(leg.get("multiplier", STANDARD_OPTION_MULTIPLIER)),
                  leg["price"], leg.get("price_basis"), leg.get("iv")) for leg in legs],
            )
        self._backup()
        return position_id

    def close_position(self, position_id: int, *, when: str | None = None) -> bool:
        with self._get_conn() as conn:
            cursor = conn.execute(
                "UPDATE paper_positions SET status = 'closed', closed_at = ?"
                " WHERE id = ? AND status = 'open'",
                (when or dt.date.today().isoformat(), position_id),
            )
            changed = cursor.rowcount > 0
        if changed:
            self._backup()
        return changed

    def delete_position(self, position_id: int) -> bool:
        """Remove a hypothetical entirely.

        Allowed, unlike a real trade: a hypothesis may be abandoned. It never
        touches the archive -- those marks belong to the market, not to this
        position, and other positions may share the same contracts.
        """
        with self._get_conn() as conn:
            conn.execute("DELETE FROM paper_legs WHERE position_id = ?", (position_id,))
            cursor = conn.execute("DELETE FROM paper_positions WHERE id = ?", (position_id,))
            removed = cursor.rowcount > 0
        if removed:
            self._backup()
        return removed

    # ------------------------------------------------------------- reading
    def positions(self, *, status: str | None = None) -> list[dict]:
        query = "SELECT * FROM paper_positions"
        params: tuple = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        query += " ORDER BY opened_at DESC, id DESC"
        with self._get_conn() as conn:
            rows = [dict(r) for r in conn.execute(query, params)]
            for row in rows:
                row["legs"] = [
                    dict(leg) for leg in conn.execute(
                        "SELECT * FROM paper_legs WHERE position_id = ? ORDER BY id",
                        (row["id"],),
                    )
                ]
        return rows

    def position(self, position_id: int) -> dict | None:
        found = [p for p in self.positions() if p["id"] == position_id]
        return found[0] if found else None


def mark_history(position: dict, marks_db) -> list[PaperMark]:
    """What the position was worth on each archived day.

    Resolved from the archive rather than stored, so it extends backwards to
    whenever archiving began and cannot disagree with it.

    A day where **any** leg is missing is reported with `complete=False`
    rather than valued at whatever the other legs happened to be worth --
    a two-leg spread priced from one leg is not a cheap approximation, it is
    a different position.
    """
    legs = position["legs"]
    if not legs:
        return []

    # Each leg's marks, keyed by day, so the intersection can be taken.
    by_leg: dict[str, dict[str, dict]] = {}
    for leg in legs:
        frame = marks_db.marks_for(leg["code"])
        by_leg[leg["code"]] = {
            str(row["as_of"]): row for _, row in frame.iterrows()
        } if not frame.empty else {}

    days = sorted({day for marks in by_leg.values() for day in marks})
    out: list[PaperMark] = []

    for day in days:
        value = 0.0
        spot = None
        complete = True
        for leg in legs:
            mark = by_leg[leg["code"]].get(day)
            if mark is None:
                complete = False
                continue
            price = mark["last_price"]
            bid, ask = mark["bid"], mark["ask"]
            # Mid where there is a quote, which is what the position is
            # actually worth; last only when nobody was quoting.
            if bid and ask:
                price = (bid + ask) / 2.0
            if price is None:
                complete = False
                continue
            value += leg["quantity"] * leg["multiplier"] * float(price)
            spot = mark["underlying_spot"] if spot is None else spot

        out.append(PaperMark(
            as_of=day, value=value, pnl=value - position["net_cost"],
            underlying_spot=spot, complete=complete,
        ))
    return out


def settlement(position: dict, *, on: dt.date, underlying_close: float) -> dict | None:
    """What an expiring position becomes.

    Without this a paper position freezes at its last mark and the record
    quietly rots -- the contract stops being quoted and nothing says why.

    A short leg finishing in the money is flagged as **assigned, described in
    words**, not silently turned into a stock position. Simulating the shares
    forward would be a different and much larger feature, and a sentence
    saying "this would have become 100 shares at 69" is honest where an
    invented stock leg would not be.
    """
    expiring = []
    for leg in position["legs"]:
        contract = parse_option_symbol(str(leg["code"]).split(".", 1)[-1])
        if contract is not None and contract.expiry <= on:
            expiring.append((leg, contract))
    if not expiring:
        return None

    value = 0.0
    assignments: list[str] = []
    for leg, contract in expiring:
        intrinsic = (max(underlying_close - contract.strike, 0.0) if contract.right == "C"
                     else max(contract.strike - underlying_close, 0.0))
        value += leg["quantity"] * leg["multiplier"] * intrinsic
        if leg["quantity"] < 0 and intrinsic > 0:
            side = "sold" if contract.right == "C" else "bought"
            shares = abs(leg["quantity"]) * leg["multiplier"]
            assignments.append(
                f"{contract.describe()} finished in the money: {shares:g} shares "
                f"would have been {side} at {contract.strike:g}"
            )

    return {
        "settled_on": on.isoformat(),
        "underlying_close": underlying_close,
        "settlement_value": value,
        "pnl": value - position["net_cost"],
        "assignments": assignments,
    }

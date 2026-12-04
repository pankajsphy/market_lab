"""SQLite-backed portfolio ledger: immutable trade/dividend/cash rows.

Position, cost-basis, and realized-gain figures are NOT stored here --
they're derived by replaying the trade history on every read (see
`ledger.py`). That's what makes editing or deleting a past transaction
safe: there's no stale running total anywhere that could desync from the
edit, only a full recompute from the raw rows.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import pandas as pd

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "portfolio.db"

# `*.db` is gitignored (see .gitignore), so this file has no safety net from
# version control -- an accidental `rm`, a `git clean -fd`, or disk trouble
# would just lose it. Every mutation therefore snapshots the file into
# `<db_dir>/backups/` afterward; `_MAX_BACKUPS` bounds how many snapshots
# pile up (oldest pruned first).
_BACKUP_DIR_NAME = "backups"
_MAX_BACKUPS = 50

_TRADE_FIELDS = {"ticker", "side", "trade_date", "shares", "price", "commission", "note", "owner", "broker"}
_DIVIDEND_FIELDS = {"ticker", "pay_date", "amount", "note", "owner"}
_CASH_FIELDS = {"type", "txn_date", "amount", "note", "owner"}

# Whose money or holding this is. Kept as a closed set so a typo can't
# silently create a third owner (the dashboard renders one panel per
# owner, so a stray value would show up as a phantom panel).
#
# Originally cash-only; trades and dividends now carry it too, because a
# single ledger covering two people's accounts cannot otherwise be
# reconciled against a broker feed -- OpenD logs in as one person, so
# "which of these trades should the broker know about" is unanswerable
# without this column.
OWNERS = ("Pankaj", "Shivani")
DEFAULT_OWNER = OWNERS[0]

# The original cash-only names, kept so existing imports keep working.
CASH_OWNERS = OWNERS
DEFAULT_CASH_OWNER = DEFAULT_OWNER

# Where a trade was executed. Only `moomoo` can be reconciled -- OpenD is the
# only broker feed this app can read -- so a trade from anywhere else would
# otherwise sit in the reconciliation report as a permanent discrepancy,
# indistinguishable from a genuinely missing fill. Recording the broker is
# what lets those be set aside instead of re-examined every time.
#
# The empty string means "not recorded", which is what every pre-existing row
# gets: it is honest about not knowing, where defaulting them to `moomoo`
# would quietly assert something untrue about the CMC trades.
BROKERS = ("moomoo", "cmc", "other")
RECONCILABLE_BROKER = "moomoo"


class PortfolioDB:
    def __init__(self, db_path: Optional[str] = None, max_backups: int = _MAX_BACKUPS):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.db_path.parent / _BACKUP_DIR_NAME
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.max_backups = max_backups
        # Suffixes the backup filename alongside the timestamp so two
        # backups taken in quick succession (same microsecond, on a
        # coarser system clock) still get distinct filenames instead of
        # one silently overwriting the other.
        self._backup_seq = 0
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _backup(self) -> Optional[Path]:
        """Snapshot the current on-disk file into `backup_dir`, then prune
        down to `max_backups` (oldest first). Called after every successful
        mutation -- see the module docstring for why.
        """
        if not self.db_path.exists():
            return None
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        self._backup_seq += 1
        dest = self.backup_dir / f"portfolio_{timestamp}_{self._backup_seq:06d}.db"
        shutil.copy2(self.db_path, dest)

        backups = sorted(self.backup_dir.glob("portfolio_*.db"))
        for stale in backups[: max(0, len(backups) - self.max_backups)]:
            stale.unlink(missing_ok=True)
        return dest

    def list_backups(self) -> list[Path]:
        """Existing snapshots, oldest first."""
        return sorted(self.backup_dir.glob("portfolio_*.db"))

    def restore_backup(self, backup_path: str | Path) -> None:
        """Overwrite the live database with a snapshot from `backup_dir`.

        Takes one more backup of the current (about-to-be-overwritten)
        state first, so restoring is itself undoable.
        """
        backup_path = Path(backup_path)
        if backup_path.parent != self.backup_dir:
            raise ValueError(f"{backup_path} is not one of this database's own backups ({self.backup_dir})")
        if not backup_path.exists():
            raise FileNotFoundError(str(backup_path))
        if self.db_path.exists():
            self._backup()
        shutil.copy2(backup_path, self.db_path)

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
                    trade_date TEXT NOT NULL,
                    shares REAL NOT NULL,
                    price REAL NOT NULL,
                    commission REAL NOT NULL DEFAULT 0,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dividends (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL,
                    pay_date TEXT NOT NULL,
                    amount REAL NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cash_transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    type TEXT NOT NULL CHECK(type IN ('DEPOSIT','WITHDRAWAL')),
                    txn_date TEXT NOT NULL,
                    amount REAL NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    owner TEXT NOT NULL DEFAULT 'Pankaj'
                )
                """
            )
            # Share splits and consolidations. Trades are kept exactly as
            # executed; the ledger converts the ones before an ex-date into
            # post-action shares (see `apply_splits`). ratio = new shares per
            # old share: 0.2 for a 1-for-5 consolidation, 2.0 for a 2-for-1 split.
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS splits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL,
                    ex_date TEXT NOT NULL,
                    ratio REAL NOT NULL CHECK(ratio > 0),
                    source TEXT NOT NULL DEFAULT 'manual',
                    note TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(ticker, ex_date)
                )
                """
            )
            # Runs after the CREATE above, so a fresh database already has the
            # column and this is a no-op; only pre-split files are altered.
            self._migrate_cash_owner(conn)
            self._migrate_owner(conn, "trades")
            self._migrate_owner(conn, "dividends")
            self._migrate_broker(conn)
            self._migrate_cash_currency(conn)

    @staticmethod
    def _migrate_owner(conn, table: str) -> None:
        """Add an `owner` column to `table`, defaulting existing rows.

        Same one-statement ADD COLUMN backfill as the cash migration below:
        every pre-existing row lands on `DEFAULT_OWNER` because it predates
        the split, and is re-attributed from the dashboard afterwards.

        The backfill is deliberately *not* inferred from the broker feed.
        Matching the ledger against OpenD's fills leaves a large ambiguous
        middle -- fills the broker no longer serves, orders filled in several
        parts, quantities that disagree -- and a wrong guess here silently
        moves someone's trade into the other person's account. A default plus
        a reassignment UI is reversible; a bad inference is not.
        """
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if "owner" not in columns:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN owner TEXT NOT NULL DEFAULT '{DEFAULT_OWNER}'"
            )

    @staticmethod
    def _migrate_broker(conn) -> None:
        """Add `trades.broker`, defaulting existing rows to '' (unrecorded).

        Deliberately not defaulted to 'moomoo'. Most rows are moomoo trades,
        but some are not, and stamping them all would turn a gap in knowledge
        into a false claim -- the reconciliation would then treat a CMC trade
        as a moomoo fill that never arrived.
        """
        columns = {row[1] for row in conn.execute("PRAGMA table_info(trades)")}
        if "broker" not in columns:
            conn.execute("ALTER TABLE trades ADD COLUMN broker TEXT NOT NULL DEFAULT ''")

    @staticmethod
    def _migrate_cash_currency(conn) -> None:
        """Add `cash_transactions.currency`, backfilling existing rows to AUD.

        Confirmed with the account holder rather than inferred: every cash
        row predating this column is an Australian dollar deposit. Guessing
        would have been the one unrecoverable mistake here, since a
        mislabelled balance is indistinguishable from a correct one once
        it is summed.
        """
        columns = {row[1] for row in conn.execute("PRAGMA table_info(cash_transactions)")}
        if "currency" not in columns:
            conn.execute(
                "ALTER TABLE cash_transactions ADD COLUMN currency TEXT NOT NULL DEFAULT 'AUD'"
            )

    @staticmethod
    def _migrate_cash_owner(conn) -> None:
        """Add `cash_transactions.owner` to databases created before cash was
        split per person.

        SQLite's ADD COLUMN backfills every existing row with the default in
        one statement, so pre-existing transactions land on
        `DEFAULT_CASH_OWNER` rather than NULL -- they predate the split and
        belong to the original single account holder. Re-attribute individual
        rows from the dashboard afterwards.
        """
        columns = {row[1] for row in conn.execute("PRAGMA table_info(cash_transactions)")}
        if "owner" not in columns:
            conn.execute(
                f"ALTER TABLE cash_transactions ADD COLUMN owner TEXT NOT NULL "
                f"DEFAULT '{DEFAULT_CASH_OWNER}'"
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    # ---------------------------------------------------------------- trades
    def insert_trade(
        self,
        *,
        ticker: str,
        side: str,
        trade_date: str,
        shares: float,
        price: float,
        commission: float = 0.0,
        note: Optional[str] = None,
        owner: str = DEFAULT_OWNER,
        broker: str = "",
    ) -> int:
        ticker = ticker.strip().upper()
        if side not in ("BUY", "SELL"):
            raise ValueError("side must be 'BUY' or 'SELL'")
        if shares <= 0:
            raise ValueError("shares must be > 0")
        # Zero is allowed, negative is not. A broker's promotional share grant
        # is a real holding acquired at no cost, and forcing a nominal price
        # onto it would invent a cost basis -- overstating what was paid and
        # understating the gain when it is sold.
        if price < 0:
            raise ValueError("price must be >= 0")
        if commission < 0:
            raise ValueError("commission must be >= 0")
        if owner not in OWNERS:
            raise ValueError(f"owner must be one of {OWNERS}")
        if broker not in ("", *BROKERS):
            raise ValueError(f"broker must be '' or one of {BROKERS}")
        now = self._now()
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                INSERT INTO trades
                    (ticker, side, trade_date, shares, price, commission, note, owner,
                     broker, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ticker, side, trade_date, shares, price, commission, note, owner, broker, now, now),
            )
            trade_id = cursor.lastrowid
        self._backup()
        return trade_id

    def update_trade(self, trade_id: int, **fields) -> None:
        if not fields:
            return
        unknown = set(fields) - _TRADE_FIELDS
        if unknown:
            raise ValueError(f"Unknown trade field(s): {unknown}")
        if "ticker" in fields and fields["ticker"] is not None:
            fields["ticker"] = fields["ticker"].strip().upper()
        if "side" in fields and fields["side"] not in ("BUY", "SELL"):
            raise ValueError("side must be 'BUY' or 'SELL'")
        if "owner" in fields and fields["owner"] not in OWNERS:
            raise ValueError(f"owner must be one of {OWNERS}")
        if "broker" in fields and fields["broker"] not in ("", *BROKERS):
            raise ValueError(f"broker must be '' or one of {BROKERS}")
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        with self._get_conn() as conn:
            cursor = conn.execute(
                f"UPDATE trades SET {set_clause}, updated_at = ? WHERE id = ?",
                (*fields.values(), self._now(), trade_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"No trade with id {trade_id}")
        self._backup()

    def delete_trade(self, trade_id: int) -> None:
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM trades WHERE id = ?", (trade_id,))
            if cursor.rowcount == 0:
                raise KeyError(f"No trade with id {trade_id}")
        self._backup()

    def list_trades(self, ticker: Optional[str] = None, owner: Optional[str] = None, *,
                    adjusted: bool = False) -> pd.DataFrame:
        """Trades as executed, or with `adjusted=True` restated for splits (`apply_splits`).

        Anything that replays positions wants `adjusted=True`; anything that
        shows or edits the recorded trade, or compares it with the broker's
        fills, wants the default.
        """
        query = (
            "SELECT id, ticker, side, trade_date, shares, price, commission, note, owner, "
            "broker, created_at, updated_at FROM trades"
        )
        clauses, params_list = [], []
        if ticker:
            clauses.append("ticker = ?")
            params_list.append(ticker.strip().upper())
        if owner:
            clauses.append("owner = ?")
            params_list.append(owner)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        params: tuple = tuple(params_list)
        query += " ORDER BY trade_date, id"
        with self._get_conn() as conn:
            df = pd.read_sql_query(query, conn, params=params)
        return self.apply_splits(df) if adjusted else df

    # ------------------------------------------------------------- dividends
    def insert_dividend(
        self, *, ticker: str, pay_date: str, amount: float, note: Optional[str] = None,
        owner: str = DEFAULT_OWNER,
    ) -> int:
        ticker = ticker.strip().upper()
        if amount <= 0:
            raise ValueError("amount must be > 0")
        if owner not in OWNERS:
            raise ValueError(f"owner must be one of {OWNERS}")
        with self._get_conn() as conn:
            cursor = conn.execute(
                "INSERT INTO dividends (ticker, pay_date, amount, note, owner, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (ticker, pay_date, amount, note, owner, self._now()),
            )
            dividend_id = cursor.lastrowid
        self._backup()
        return dividend_id

    def update_dividend(self, dividend_id: int, **fields) -> None:
        if not fields:
            return
        unknown = set(fields) - _DIVIDEND_FIELDS
        if unknown:
            raise ValueError(f"Unknown dividend field(s): {unknown}")
        if "owner" in fields and fields["owner"] not in OWNERS:
            raise ValueError(f"owner must be one of {OWNERS}")
        if "ticker" in fields and fields["ticker"] is not None:
            fields["ticker"] = fields["ticker"].strip().upper()
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        with self._get_conn() as conn:
            cursor = conn.execute(
                f"UPDATE dividends SET {set_clause} WHERE id = ?", (*fields.values(), dividend_id)
            )
            if cursor.rowcount == 0:
                raise KeyError(f"No dividend with id {dividend_id}")
        self._backup()

    def delete_dividend(self, dividend_id: int) -> None:
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM dividends WHERE id = ?", (dividend_id,))
            if cursor.rowcount == 0:
                raise KeyError(f"No dividend with id {dividend_id}")
        self._backup()

    def list_dividends(self, ticker: Optional[str] = None, owner: Optional[str] = None) -> pd.DataFrame:
        query = "SELECT id, ticker, pay_date, amount, note, owner, created_at FROM dividends"
        clauses, params_list = [], []
        if ticker:
            clauses.append("ticker = ?")
            params_list.append(ticker.strip().upper())
        if owner:
            clauses.append("owner = ?")
            params_list.append(owner)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        params: tuple = tuple(params_list)
        query += " ORDER BY pay_date, id"
        with self._get_conn() as conn:
            return pd.read_sql_query(query, conn, params=params)

    # ---------------------------------------------------------------- splits
    def list_splits(self, ticker: Optional[str] = None) -> pd.DataFrame:
        query = "SELECT id, ticker, ex_date, ratio, source, note, created_at FROM splits"
        params: tuple = ()
        if ticker:
            query += " WHERE ticker = ?"
            params = (ticker.strip().upper(),)
        query += " ORDER BY ticker, ex_date"
        with self._get_conn() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def upsert_split(self, *, ticker: str, ex_date: str, ratio: float, source: str = "manual",
                     note: Optional[str] = None) -> int:
        """Record a split or consolidation; re-recording the same ticker and ex-date updates it."""
        if ratio <= 0:
            raise ValueError("ratio must be positive (0.2 for a 1-for-5 consolidation)")
        ticker = ticker.strip().upper()
        with self._get_conn() as conn:
            conn.execute(
                "INSERT INTO splits(ticker, ex_date, ratio, source, note, created_at) VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(ticker, ex_date) DO UPDATE SET ratio = excluded.ratio, source = excluded.source,"
                " note = excluded.note",
                (ticker, ex_date, float(ratio), source, note, self._now()),
            )
            row = conn.execute("SELECT id FROM splits WHERE ticker = ? AND ex_date = ?", (ticker, ex_date)).fetchone()
        return int(row[0])

    def delete_split(self, split_id: int) -> bool:
        with self._get_conn() as conn:
            return conn.execute("DELETE FROM splits WHERE id = ?", (split_id,)).rowcount > 0

    def apply_splits(self, trades: pd.DataFrame) -> pd.DataFrame:
        """`trades` restated in post-split shares, for the ledger.

        A trade dated before a split's ex-date has its shares multiplied by
        the ratio and its price divided by it, so its value, cost basis and
        realised gain are unchanged -- only the share count moves onto the
        same basis as today's quotes and later trades. Several splits on one
        ticker compound. Rows the split touched carry `split_factor` (the
        combined ratio) so a view can say so; others have 1.0.

        Never written back: the trades table keeps what was executed, which
        is what the broker reconciliation compares against.
        """
        out = trades.copy()
        out["split_factor"] = 1.0
        if out.empty:
            return out
        splits = self.list_splits()
        if splits.empty:
            return out
        for row in splits.itertuples():
            mask = (out["ticker"].str.upper() == row.ticker) & (out["trade_date"].astype(str) < row.ex_date)
            if not mask.any():
                continue
            out.loc[mask, "shares"] = (out.loc[mask, "shares"] * row.ratio).round(6)
            out.loc[mask, "price"] = out.loc[mask, "price"] / row.ratio
            out.loc[mask, "split_factor"] = out.loc[mask, "split_factor"] * row.ratio
        return out

    # ------------------------------------------------------------------ cash
    def insert_cash(
        self, *, type: str, txn_date: str, amount: float, note: Optional[str] = None,  # noqa: A002
        owner: str = DEFAULT_CASH_OWNER,
    ) -> int:
        if type not in ("DEPOSIT", "WITHDRAWAL"):
            raise ValueError("type must be 'DEPOSIT' or 'WITHDRAWAL'")
        if amount <= 0:
            raise ValueError("amount must be > 0")
        if owner not in CASH_OWNERS:
            raise ValueError(f"owner must be one of {CASH_OWNERS}")
        with self._get_conn() as conn:
            cursor = conn.execute(
                "INSERT INTO cash_transactions (type, txn_date, amount, note, created_at, owner) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (type, txn_date, amount, note, self._now(), owner),
            )
            cash_id = cursor.lastrowid
        self._backup()
        return cash_id

    def update_cash(self, cash_id: int, **fields) -> None:
        if not fields:
            return
        unknown = set(fields) - _CASH_FIELDS
        if unknown:
            raise ValueError(f"Unknown cash field(s): {unknown}")
        if "type" in fields and fields["type"] not in ("DEPOSIT", "WITHDRAWAL"):
            raise ValueError("type must be 'DEPOSIT' or 'WITHDRAWAL'")
        if "owner" in fields and fields["owner"] not in CASH_OWNERS:
            raise ValueError(f"owner must be one of {CASH_OWNERS}")
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        with self._get_conn() as conn:
            cursor = conn.execute(
                f"UPDATE cash_transactions SET {set_clause} WHERE id = ?", (*fields.values(), cash_id)
            )
            if cursor.rowcount == 0:
                raise KeyError(f"No cash transaction with id {cash_id}")
        self._backup()

    def delete_cash(self, cash_id: int) -> None:
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM cash_transactions WHERE id = ?", (cash_id,))
            if cursor.rowcount == 0:
                raise KeyError(f"No cash transaction with id {cash_id}")
        self._backup()

    def list_cash(self) -> pd.DataFrame:
        query = (
            "SELECT id, type, txn_date, amount, note, created_at, owner, currency "
            "FROM cash_transactions ORDER BY txn_date, id"
        )
        with self._get_conn() as conn:
            return pd.read_sql_query(query, conn)

    def cash_balance(self) -> float:
        """Total cash **in AUD only**.

        Kept for callers that predate multi-currency cash. A single number
        cannot answer "how much cash" once there is more than one currency,
        so this answers for the base currency rather than summing across
        them, which is what it silently used to do.
        """
        return self.cash_balance_by_currency().get("AUD", 0.0)

    def cash_balance_by_currency(self) -> dict[str, float]:
        """Cash balance per currency code -- never summed across them."""
        cash = self.list_cash()
        if cash.empty:
            return {}
        signed = cash["amount"].where(cash["type"] == "DEPOSIT", -cash["amount"])
        return {
            str(code): float(total)
            for code, total in signed.groupby(cash["currency"]).sum().items()
        }

    # ------------------------------------------------------- back-compat shim
    def get_positions(self) -> pd.DataFrame:
        """Open positions only, computed via ledger replay.

        Kept for `portfolio.analysis.analyse_portfolio`, which only reads
        the `ticker` column -- everything else here is best-effort filler
        so the shape still resembles the old `positions` table.
        """
        from . import ledger

        by_ticker = ledger.group_trades_by_ticker(self.list_trades(adjusted=True))
        open_positions = [p for p in ledger.compute_holdings(by_ticker) if p.status == "Open"]
        return pd.DataFrame(
            [
                {
                    "ticker": p.ticker,
                    "shares": p.shares,
                    "avg_price": p.avg_cost,
                    "total_cost": p.total_cost,
                }
                for p in open_positions
            ]
        )

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from .live_prices import fetch_live_prices, get_connection_status

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "portfolio.db"


class PortfolioDB:
    """SQLite-backed stock portfolio tracker."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _column_exists(self, conn: sqlite3.Connection, table_name: str, column_name: str) -> bool:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return any(r["name"] == column_name for r in rows)

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    ticker TEXT PRIMARY KEY,
                    shares REAL NOT NULL,
                    total_cost REAL NOT NULL,
                    avg_price REAL NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticker TEXT NOT NULL,
                    side TEXT NOT NULL,
                    shares REAL NOT NULL,
                    price REAL NOT NULL,
                    total_value REAL NOT NULL,
                    realized_pnl REAL,
                    created_at TEXT NOT NULL
                )
                """
            )

            if not self._column_exists(conn, "trades", "realized_pnl"):
                conn.execute("ALTER TABLE trades ADD COLUMN realized_pnl REAL")

    def add_stock(self, ticker: str, price: float, shares: float) -> None:
        ticker = ticker.strip().upper()
        if shares <= 0:
            raise ValueError("shares must be > 0")
        if price <= 0:
            raise ValueError("price must be > 0")

        now = datetime.now(timezone.utc).isoformat()

        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT ticker, shares, total_cost FROM positions WHERE ticker = ?",
                (ticker,),
            ).fetchone()

            additional_cost = price * shares
            if row is None:
                new_shares = shares
                new_total_cost = additional_cost
            else:
                new_shares = float(row["shares"]) + shares
                new_total_cost = float(row["total_cost"]) + additional_cost

            new_avg_price = new_total_cost / new_shares

            conn.execute(
                """
                INSERT INTO positions (ticker, shares, total_cost, avg_price, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET
                    shares = excluded.shares,
                    total_cost = excluded.total_cost,
                    avg_price = excluded.avg_price,
                    updated_at = excluded.updated_at
                """,
                (ticker, new_shares, new_total_cost, new_avg_price, now),
            )

            conn.execute(
                """
                INSERT INTO trades (ticker, side, shares, price, total_value, realized_pnl, created_at)
                VALUES (?, 'BUY', ?, ?, ?, NULL, ?)
                """,
                (ticker, shares, price, additional_cost, now),
            )

    def sell_stock(self, ticker: str, price: float, shares: float) -> float:
        ticker = ticker.strip().upper()
        if shares <= 0:
            raise ValueError("shares must be > 0")
        if price <= 0:
            raise ValueError("price must be > 0")

        now = datetime.now(timezone.utc).isoformat()

        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT shares, total_cost, avg_price FROM positions WHERE ticker = ?",
                (ticker,),
            ).fetchone()

            if row is None:
                raise ValueError(f"No existing position found for {ticker}")

            current_shares = float(row["shares"])
            current_total_cost = float(row["total_cost"])
            avg_price = float(row["avg_price"])

            if shares > current_shares:
                raise ValueError(
                    f"Cannot sell {shares} shares of {ticker}; only {current_shares} available"
                )

            sold_cost_basis = avg_price * shares
            proceeds = price * shares
            realized_pnl = proceeds - sold_cost_basis

            remaining_shares = current_shares - shares
            if abs(remaining_shares) < 1e-12:
                remaining_shares = 0.0

            if remaining_shares == 0.0:
                conn.execute("DELETE FROM positions WHERE ticker = ?", (ticker,))
            else:
                remaining_total_cost = current_total_cost - sold_cost_basis
                if abs(remaining_total_cost) < 1e-10:
                    remaining_total_cost = 0.0

                conn.execute(
                    """
                    UPDATE positions
                    SET shares = ?, total_cost = ?, avg_price = ?, updated_at = ?
                    WHERE ticker = ?
                    """,
                    (remaining_shares, remaining_total_cost, avg_price, now, ticker),
                )

            conn.execute(
                """
                INSERT INTO trades (ticker, side, shares, price, total_value, realized_pnl, created_at)
                VALUES (?, 'SELL', ?, ?, ?, ?, ?)
                """,
                (ticker, shares, price, proceeds, realized_pnl, now),
            )

            return realized_pnl

    def get_positions(self) -> pd.DataFrame:
        with self._get_conn() as conn:
            return pd.read_sql_query(
                """
                SELECT ticker, shares, avg_price, total_cost, updated_at
                FROM positions
                ORDER BY ticker
                """,
                conn,
            )

    def get_trade_history(self) -> pd.DataFrame:
        with self._get_conn() as conn:
            return pd.read_sql_query(
                """
                SELECT id, ticker, side, shares, price, total_value, realized_pnl, created_at
                FROM trades
                ORDER BY id
                """,
                conn,
            )

    def realized_pnl_summary(self) -> Dict[str, float]:
        with self._get_conn() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(realized_pnl), 0.0) AS realized_pnl,
                    COUNT(*) AS trade_count,
                    COALESCE(SUM(CASE WHEN side = 'SELL' THEN 1 ELSE 0 END), 0) AS sell_count
                FROM trades
                """
            ).fetchone()

        return {
            "realized_pnl": float(row["realized_pnl"]),
            "trade_count": int(row["trade_count"]),
            "sell_count": int(row["sell_count"]),
        }

    def _fetch_live_prices(self, tickers: List[str], timeout: int = 10) -> Dict[str, Optional[float]]:
        return fetch_live_prices(tickers, timeout=timeout)

    def futu_connection_status(self) -> Dict[str, object]:
        return get_connection_status()

    def compute_pnl(self) -> pd.DataFrame:
        positions = self.get_positions()
        if positions.empty:
            return positions

        tickers = positions["ticker"].astype(str).tolist()
        prices = self._fetch_live_prices(tickers)

        df = positions.copy()
        df["current_price"] = df["ticker"].map(prices)
        df["market_value"] = df["current_price"] * df["shares"]
        df["pnl"] = df["market_value"] - df["total_cost"]
        df["pnl_pct"] = (df["pnl"] / df["total_cost"]) * 100

        return df[
            [
                "ticker",
                "shares",
                "avg_price",
                "current_price",
                "total_cost",
                "market_value",
                "pnl",
                "pnl_pct",
                "updated_at",
            ]
        ].sort_values("pnl", ascending=False)

    def portfolio_totals(self) -> Dict[str, float]:
        pnl_df = self.compute_pnl()
        if pnl_df.empty:
            return {
                "total_cost": 0.0,
                "priced_cost": 0.0,
                "unpriced_cost": 0.0,
                "total_market_value": 0.0,
                "total_pnl": 0.0,
                "total_pnl_pct": 0.0,
                "unpriced_positions": 0,
            }

        priced_df = pnl_df[pnl_df["market_value"].notna()]
        total_cost = float(pnl_df["total_cost"].sum())
        priced_cost = float(priced_df["total_cost"].sum())
        total_market_value = float(priced_df["market_value"].sum())
        total_pnl = total_market_value - priced_cost

        return {
            "total_cost": total_cost,
            "priced_cost": priced_cost,
            "unpriced_cost": total_cost - priced_cost,
            "total_market_value": total_market_value,
            "total_pnl": total_pnl,
            "total_pnl_pct": (total_pnl / priced_cost) * 100 if priced_cost else 0.0,
            "unpriced_positions": int(pnl_df["market_value"].isna().sum()),
        }

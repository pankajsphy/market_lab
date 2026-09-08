"""SQLite persistence for screener runs.

One row per (run_date, ticker) -- mirrors portfolio/db.py's sqlite3 pattern
(a thin class wrapping a single DB file, methods returning pd.DataFrame via
pd.read_sql_query). The UI reads from this DB rather than re-running the
pipeline, so a run's results stay browsable after the fact and across past
weekends.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "screener.db"

_COLUMNS = [
    "ticker", "market", "score", "trend_bias", "trend_points", "n_active_long_levels",
    "confluence_points", "profile_shape", "value_area_position", "value_area_points",
    "rsi", "rsi_points", "divergence", "divergence_points",
    "price", "market_cap", "sector", "watchlist",
]


class ScreenerDB:
    def __init__(self, db_path: str | Path | None = None):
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
                CREATE TABLE IF NOT EXISTS screener_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    market TEXT NOT NULL,
                    score REAL NOT NULL,
                    trend_bias TEXT,
                    trend_points REAL,
                    n_active_long_levels INTEGER,
                    confluence_points REAL,
                    profile_shape TEXT,
                    value_area_position TEXT,
                    value_area_points REAL,
                    rsi REAL,
                    rsi_points REAL,
                    divergence TEXT,
                    divergence_points REAL,
                    price REAL,
                    market_cap REAL,
                    sector TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_date, ticker)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_screener_runs_run_date ON screener_runs(run_date)"
            )
            if not self._column_exists(conn, "screener_runs", "watchlist"):
                conn.execute("ALTER TABLE screener_runs ADD COLUMN watchlist INTEGER NOT NULL DEFAULT 0")
            # Divergence joined the score after these tables existed. Nullable
            # rather than defaulted: an old run genuinely did not measure it,
            # and a 0 would read as "measured, found nothing".
            if not self._column_exists(conn, "screener_runs", "divergence"):
                conn.execute("ALTER TABLE screener_runs ADD COLUMN divergence TEXT")
                conn.execute("ALTER TABLE screener_runs ADD COLUMN divergence_points REAL")

    def save_run(self, run_date: str, results_df: pd.DataFrame, created_at: str) -> None:
        """Persist one weekend run's ranked results.

        Re-running for the same `run_date` replaces that date's rows
        (idempotent re-runs), rather than accumulating duplicates.
        """
        with self._get_conn() as conn:
            conn.execute("DELETE FROM screener_runs WHERE run_date = ?", (run_date,))
            for _, row in results_df.iterrows():
                conn.execute(
                    f"""
                    INSERT INTO screener_runs (run_date, {", ".join(_COLUMNS)}, created_at)
                    VALUES ({", ".join(["?"] * (len(_COLUMNS) + 2))})
                    """,
                    (run_date, *(row.get(c) for c in _COLUMNS), created_at),
                )

    def list_run_dates(self) -> list[str]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT run_date FROM screener_runs ORDER BY run_date DESC"
            ).fetchall()
        return [r["run_date"] for r in rows]

    def latest_run_date(self) -> str | None:
        dates = self.list_run_dates()
        return dates[0] if dates else None

    def get_run(self, run_date: str | None = None) -> pd.DataFrame:
        """Ranked results for `run_date` (or the most recent run if omitted)."""
        if run_date is None:
            run_date = self.latest_run_date()
        if run_date is None:
            return pd.DataFrame(columns=["run_date", *_COLUMNS, "created_at"])

        with self._get_conn() as conn:
            return pd.read_sql_query(
                f"""
                SELECT run_date, {", ".join(_COLUMNS)}, created_at
                FROM screener_runs
                WHERE run_date = ?
                ORDER BY score DESC
                """,
                conn,
                params=(run_date,),
            )

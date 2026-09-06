"""SQLite persistence for probability sweeps.

One row per (run_date, ticker, setup, horizon, variant, exit parameters) --
mirrors `screener/db.py`'s pattern (a thin class over one DB file, methods
returning `pd.DataFrame` via `pd.read_sql_query`, the file living next to the
package under a gitignored `data/`).

The unique key is wide on purpose. The same setup on the same ticker measured
on the intraday horizon and on the swing horizon are two different results, not
a conflict, and so are the same measurement under a 1x and a 2x target. Keying
on all of it means a re-run overwrites exactly what it re-measured and nothing
else, so a sweep can be resumed or extended a slice at a time.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from market_lab.probabilities.measure import SetupMeasurement

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "probabilities.db"

_MEASUREMENT_COLUMNS = [
    "setup", "horizon", "variant", "levels", "entered", "no_entry",
    "wins", "losses", "timeouts", "session_closes",
    "win_rate", "win_rate_lb", "avg_r", "total_r", "max_dd_r", "planned_rrr",
    "bars", "sessions", "exit_rule", "stop_atr_mult", "target_atr_mult", "note",
]
_COLUMNS = ["ticker", "market", "family", "ktype", "lookback_days", *_MEASUREMENT_COLUMNS]

_KEY = ("run_date", "ticker", "setup", "horizon", "variant", "ktype",
        "exit_rule", "stop_atr_mult", "target_atr_mult")


class ProbabilityDB:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS setup_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    market TEXT,
                    setup TEXT NOT NULL,
                    family TEXT,
                    horizon TEXT NOT NULL,
                    variant TEXT NOT NULL DEFAULT 'raw',
                    ktype TEXT NOT NULL,
                    lookback_days INTEGER,
                    bars INTEGER,
                    sessions INTEGER,
                    levels INTEGER,
                    entered INTEGER,
                    no_entry INTEGER,
                    wins INTEGER,
                    losses INTEGER,
                    timeouts INTEGER,
                    session_closes INTEGER,
                    win_rate REAL,
                    win_rate_lb REAL,
                    avg_r REAL,
                    total_r REAL,
                    max_dd_r REAL,
                    planned_rrr REAL,
                    exit_rule TEXT,
                    stop_atr_mult REAL,
                    target_atr_mult REAL,
                    note TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(run_date, ticker, setup, horizon, variant, ktype,
                           exit_rule, stop_atr_mult, target_atr_mult)
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_setup_stats_run_date ON setup_stats(run_date)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_setup_stats_lookup ON setup_stats(horizon, setup, ticker)"
            )

    def save(
        self,
        run_date: str,
        ticker: str,
        market: str,
        family: str,
        ktype: str,
        lookback_days: int,
        measurement: SetupMeasurement,
        created_at: str,
    ) -> None:
        """Upsert one measured row. Re-measuring the same slice replaces it."""
        values = asdict(measurement) | {
            "ticker": ticker, "market": market, "family": family,
            "ktype": ktype, "lookback_days": lookback_days,
        }
        columns = ["run_date", *_COLUMNS, "created_at"]
        placeholders = ", ".join(["?"] * len(columns))
        updatable = [c for c in _COLUMNS if c not in _KEY] + ["market", "family", "created_at"]

        with self._get_conn() as conn:
            conn.execute(
                f"""
                INSERT INTO setup_stats ({", ".join(columns)}) VALUES ({placeholders})
                ON CONFLICT(run_date, ticker, setup, horizon, variant, ktype,
                            exit_rule, stop_atr_mult, target_atr_mult)
                DO UPDATE SET {", ".join(f"{c}=excluded.{c}" for c in dict.fromkeys(updatable))}
                """,
                (run_date, *(values.get(c) for c in _COLUMNS), created_at),
            )

    def save_many(self, rows: list[dict]) -> None:
        """`save()` for a batch of `{run_date, ticker, market, family, ktype,
        lookback_days, measurement, created_at}` dicts."""
        for row in rows:
            self.save(**row)

    def list_runs(self) -> list[str]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT run_date FROM setup_stats ORDER BY run_date DESC"
            ).fetchall()
        return [r["run_date"] for r in rows]

    def latest_run(self) -> str | None:
        runs = self.list_runs()
        return runs[0] if runs else None

    def load_run(self, run_date: str | None = None, *, horizon: str | None = None) -> pd.DataFrame:
        """Every row from `run_date` (default: the most recent run)."""
        if run_date is None:
            run_date = self.latest_run()
        if run_date is None:
            return pd.DataFrame(columns=["run_date", *_COLUMNS, "created_at"])

        query = "SELECT run_date, " + ", ".join(_COLUMNS) + ", created_at FROM setup_stats WHERE run_date = ?"
        params: list = [run_date]
        if horizon:
            query += " AND horizon = ?"
            params.append(horizon)

        with self._get_conn() as conn:
            return pd.read_sql_query(query + " ORDER BY ticker, setup, variant", conn, params=params)

    def latest_per_ticker_setup(self, *, horizon: str | None = None, variant: str = "raw") -> pd.DataFrame:
        """The most recent measurement of each (ticker, setup, horizon), across
        runs -- what to read when the question is "where do things stand now?"
        rather than "what did the run on this date say?".
        """
        query = """
            SELECT * FROM setup_stats s
            WHERE s.run_date = (
                SELECT MAX(run_date) FROM setup_stats t
                WHERE t.ticker = s.ticker AND t.setup = s.setup
                  AND t.horizon = s.horizon AND t.variant = s.variant
            ) AND s.variant = ?
        """
        params: list = [variant]
        if horizon:
            query += " AND s.horizon = ?"
            params.append(horizon)

        with self._get_conn() as conn:
            return pd.read_sql_query(query + " ORDER BY ticker, setup", conn, params=params)

"""SQLite storage for the daily swing plans.

One row per plan written: the markdown Claude wrote, the measured profile it
was written from (so the page can show the numbers beside the prose without
recomputing them, and a later reader can see exactly what the plan saw), the
session those numbers describe, and the close then.

Kept apart from research notes on purpose. A research note is fed back into
the next question about the name; a swing plan is a dated snapshot, read on
its own page, and a stop zone from Tuesday's plan has no business steering
Thursday's research.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "swing_plans.db"


def _title(text: str) -> str:
    return next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("# ")), "")


class SwingPlansDB:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS swing_plans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    session TEXT NOT NULL,      -- last completed session the levels describe
                    written_at TEXT NOT NULL,   -- UTC ISO
                    price REAL,
                    title TEXT NOT NULL,
                    text TEXT NOT NULL,
                    profile TEXT NOT NULL,      -- JSON from core.swing_profile.profile
                    duration_ms INTEGER
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS swing_plans_symbol ON swing_plans(symbol, written_at)")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def add(self, symbol: str, text: str, profile: dict, *, duration_ms: int | None = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO swing_plans(symbol, session, written_at, price, title, text, profile, duration_ms)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (symbol, profile.get("session", ""), datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 profile.get("price"), _title(text), text, json.dumps(profile), duration_ms),
            )
            return int(cur.lastrowid)

    def latest(self) -> list[dict]:
        """The newest plan per symbol, without text or profile -- the page's list."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, symbol, session, written_at, price, title FROM swing_plans p"
                " WHERE id = (SELECT MAX(id) FROM swing_plans q WHERE q.symbol = p.symbol)"
                " ORDER BY symbol"
            ).fetchall()
        return [dict(r) for r in rows]

    def history(self, symbol: str, limit: int = 30) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, symbol, session, written_at, price, title FROM swing_plans"
                " WHERE symbol = ? ORDER BY id DESC LIMIT ?", (symbol, limit)
            ).fetchall()
        return [dict(r) for r in rows]

    def get(self, plan_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM swing_plans WHERE id = ?", (plan_id,)).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["profile"] = json.loads(out["profile"])
        return out

    def delete(self, plan_id: int) -> bool:
        with self._conn() as conn:
            return conn.execute("DELETE FROM swing_plans WHERE id = ?", (plan_id,)).rowcount > 0

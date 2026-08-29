"""SQLite-backed storage for user-drawn chart shapes/annotations
(trendlines, rectangles, text notes), one row per (symbol, ktype) pair --
that's the chart's own coordinate space, so a drawing made on the daily
chart has no meaningful position on the 15min chart's x/y axes.

Deliberately no backup-on-write here (contrast `portfolio.db.PortfolioDB`,
which snapshots on every mutation): this is low-stakes, frequently-resaved
UI-preference data, not financial records -- per-write full-file backups
would churn heavily during an active drawing session for no real safety
benefit.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "chart_annotations.db"


class AnnotationsDB:
    def __init__(self, db_path: Optional[str] = None):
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
                CREATE TABLE IF NOT EXISTS chart_annotations (
                    symbol TEXT NOT NULL,
                    ktype TEXT NOT NULL,
                    shapes_json TEXT NOT NULL,
                    annotations_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (symbol, ktype)
                )
                """
            )

    def get(self, symbol: str, ktype: str) -> Optional[dict]:
        """`{"shapes": [...], "annotations": [...]}` for this (symbol,
        ktype), or `None` if nothing's been saved yet.
        """
        symbol = symbol.strip().upper()
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT shapes_json, annotations_json FROM chart_annotations WHERE symbol = ? AND ktype = ?",
                (symbol, ktype),
            ).fetchone()
        if row is None:
            return None
        return {"shapes": json.loads(row["shapes_json"]), "annotations": json.loads(row["annotations_json"])}

    def upsert(self, symbol: str, ktype: str, shapes: list[dict], annotations: list[dict]) -> None:
        symbol = symbol.strip().upper()
        now = datetime.now(timezone.utc).isoformat()
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO chart_annotations (symbol, ktype, shapes_json, annotations_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol, ktype) DO UPDATE SET
                    shapes_json = excluded.shapes_json,
                    annotations_json = excluded.annotations_json,
                    updated_at = excluded.updated_at
                """,
                (symbol, ktype, json.dumps(shapes), json.dumps(annotations), now),
            )

    def clear(self, symbol: str, ktype: str) -> None:
        """Idempotent -- no error if there was nothing saved for this pair."""
        symbol = symbol.strip().upper()
        with self._get_conn() as conn:
            conn.execute("DELETE FROM chart_annotations WHERE symbol = ? AND ktype = ?", (symbol, ktype))

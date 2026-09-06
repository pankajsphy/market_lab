"""SQLite-backed storage for the dashboard's tabs and their chart cards.

A *tab* is a named workspace holding a ticker and an ordered set of cards;
a *card* is one chart -- everything `core.plotly_charts` needs to draw it
(symbol, interval, lookback, indicator selection) plus its size in the
grid. One tab might be a single full chart, the next a multi-timeframe
study of one ticker, the next a different ticker entirely.

A card's `symbol` is nullable: NULL means "whatever this tab is showing",
so retickering a multi-timeframe tab is one edit rather than one per card.
A non-NULL value pins that card to its own ticker, which is what lets two
names sit side by side in the same tab.

Deliberately no backup-on-write, and deliberately not in `portfolio.db` --
this is the same category as `annotations_db` (UI-preference data resaved
on every resize) rather than financial records worth snapshotting on every
mutation. See that module's docstring for the full argument.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "chart_cards.db"

# What a brand-new tab's first card shows. Daily 4DX.AX for the same reason
# App.tsx defaults to it: `.AX` symbols route through yfinance rather than
# the Moomoo/Futu gateway, so the chart loads even with OpenD down.
DEFAULT_SYMBOL = "4DX.AX"
DEFAULT_KTYPE = "daily"
DEFAULT_LOOKBACK_DAYS = 90
# Every candlestick pattern the catalog knows, plus the 10/30 EMA pair, on
# top of the structure/volume baseline. Listed explicitly rather than derived
# from the catalog: this is the *default*, and it should not silently change
# the day a new detector is added to `indicators_catalog`.
_CANDLESTICK_PATTERNS = [
    "hammer", "inverted_hammer", "shooting_star", "hanging_man",
    "dragonfly_doji", "gravestone_doji", "bullish_marubozu", "bearish_marubozu",
    "bullish_engulfing", "bearish_engulfing", "piercing_line", "dark_cloud_cover",
    "bearish_sash", "upside_tasuki_gap", "downside_tasuki_gap", "morning_star",
    "evening_star", "three_white_soldiers", "three_black_crows",
    "rising_three_methods", "falling_three_methods",
]

DEFAULT_INDICATORS = ["structure", "volume", "ema10", "ema30", *_CANDLESTICK_PATTERNS]
DEFAULT_CARD_WIDTH = 1
DEFAULT_CARD_HEIGHT = 520


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CardsDB:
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
                CREATE TABLE IF NOT EXISTS dashboard_tabs (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chart_cards (
                    id TEXT PRIMARY KEY,
                    tab_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    symbol TEXT,
                    ktype TEXT NOT NULL,
                    indicator_ktype TEXT NOT NULL DEFAULT '',
                    lookback_days INTEGER NOT NULL,
                    indicators_json TEXT NOT NULL,
                    width INTEGER NOT NULL,
                    height INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            # No FOREIGN KEY: SQLite leaves enforcement off unless every
            # connection sets `PRAGMA foreign_keys = ON`, and nothing else in
            # this codebase uses them. `delete_tab` removes a tab's cards
            # explicitly instead, which is honest about where the rule lives.
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cards_tab ON chart_cards(tab_id, position)")

    # ------------------------------------------------------------- tabs
    def list_tabs(self) -> list[dict]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT id, name, symbol, position FROM dashboard_tabs ORDER BY position, id"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_tab(self, tab_id: str, name: str, symbol: str = DEFAULT_SYMBOL) -> dict:
        """Append a tab at the end of the strip."""
        symbol = symbol.strip().upper()
        with self._get_conn() as conn:
            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS next FROM dashboard_tabs"
            ).fetchone()["next"]
            conn.execute(
                "INSERT INTO dashboard_tabs (id, name, symbol, position, updated_at) VALUES (?, ?, ?, ?, ?)",
                (tab_id, name, symbol, position, _now()),
            )
        return {"id": tab_id, "name": name, "symbol": symbol, "position": position}

    def update_tab(self, tab_id: str, **fields) -> None:
        allowed = {"name", "symbol"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown tab field(s): {unknown}")
        if not fields:
            return
        if "symbol" in fields:
            fields["symbol"] = str(fields["symbol"]).strip().upper()
        # Key names come from the allowlist above, never from the caller, so
        # interpolating them into the SET clause is safe; values stay bound.
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        with self._get_conn() as conn:
            cursor = conn.execute(
                f"UPDATE dashboard_tabs SET {set_clause}, updated_at = ? WHERE id = ?",
                (*fields.values(), _now(), tab_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"No tab with id {tab_id}")

    def delete_tab(self, tab_id: str) -> None:
        """Removes the tab and every card on it."""
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM dashboard_tabs WHERE id = ?", (tab_id,))
            if cursor.rowcount == 0:
                raise KeyError(f"No tab with id {tab_id}")
            conn.execute("DELETE FROM chart_cards WHERE tab_id = ?", (tab_id,))

    def reorder_tabs(self, tab_ids: list[str]) -> None:
        with self._get_conn() as conn:
            for position, tab_id in enumerate(tab_ids):
                conn.execute(
                    "UPDATE dashboard_tabs SET position = ?, updated_at = ? WHERE id = ?",
                    (position, _now(), tab_id),
                )

    # ------------------------------------------------------------ cards
    def list_cards(self, tab_id: str) -> list[dict]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chart_cards WHERE tab_id = ? ORDER BY position, id", (tab_id,)
            ).fetchall()
        return [self._row_to_card(r) for r in rows]

    def get_card(self, card_id: str) -> dict:
        """One card by id. Needed by the full-size chart view, which is a
        standalone route: it loads from a bare URL with no dashboard state to
        read the card out of.
        """
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM chart_cards WHERE id = ?", (card_id,)).fetchone()
        if row is None:
            raise KeyError(f"No card {card_id!r}")
        return self._row_to_card(row)

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> dict:
        card = dict(row)
        card["indicators"] = json.loads(card.pop("indicators_json"))
        card.pop("updated_at", None)
        return card

    def create_card(
        self,
        card_id: str,
        tab_id: str,
        *,
        symbol: Optional[str] = None,
        ktype: str = DEFAULT_KTYPE,
        indicator_ktype: str = "",
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        indicators: Optional[list[str]] = None,
        width: int = DEFAULT_CARD_WIDTH,
        height: int = DEFAULT_CARD_HEIGHT,
    ) -> dict:
        indicators = list(DEFAULT_INDICATORS if indicators is None else indicators)
        symbol = symbol.strip().upper() if symbol else None
        with self._get_conn() as conn:
            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 AS next FROM chart_cards WHERE tab_id = ?",
                (tab_id,),
            ).fetchone()["next"]
            conn.execute(
                """
                INSERT INTO chart_cards (
                    id, tab_id, position, symbol, ktype, indicator_ktype,
                    lookback_days, indicators_json, width, height, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    card_id, tab_id, position, symbol, ktype, indicator_ktype,
                    lookback_days, json.dumps(indicators), width, height, _now(),
                ),
            )
        return {
            "id": card_id, "tab_id": tab_id, "position": position, "symbol": symbol,
            "ktype": ktype, "indicator_ktype": indicator_ktype, "lookback_days": lookback_days,
            "indicators": indicators, "width": width, "height": height,
        }

    def update_card(self, card_id: str, **fields) -> None:
        allowed = {
            "symbol", "ktype", "indicator_ktype", "lookback_days", "indicators", "width", "height",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown card field(s): {unknown}")
        if not fields:
            return
        if "indicators" in fields:
            fields["indicators_json"] = json.dumps(list(fields.pop("indicators")))
        if "symbol" in fields:
            # Empty string means "back to inheriting the tab's symbol".
            raw = fields["symbol"]
            fields["symbol"] = raw.strip().upper() if raw else None
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        with self._get_conn() as conn:
            cursor = conn.execute(
                f"UPDATE chart_cards SET {set_clause}, updated_at = ? WHERE id = ?",
                (*fields.values(), _now(), card_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"No card with id {card_id}")

    def delete_card(self, card_id: str) -> None:
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM chart_cards WHERE id = ?", (card_id,))
            if cursor.rowcount == 0:
                raise KeyError(f"No card with id {card_id}")

    def reorder_cards(self, card_ids: list[str]) -> None:
        with self._get_conn() as conn:
            for position, card_id in enumerate(card_ids):
                conn.execute(
                    "UPDATE chart_cards SET position = ?, updated_at = ? WHERE id = ?",
                    (position, _now(), card_id),
                )

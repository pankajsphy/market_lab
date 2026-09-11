"""SQLite-backed storage for chart templates.

A *template* is a saved way of looking at a chart: an interval, a lookback, an
optional separate interval for the indicator panels, and the set of indicators
and setups turned on. Applying one to a card replaces exactly those fields.

**A template never carries a symbol.** It is a way of looking, not a thing to
look at -- the whole point is to drop the same study onto whichever ticker is
in front of you. A template that pinned a symbol would be a saved card, which
is what a dashboard tab already is.

Indicators and setups are one list because the catalog already treats them as
one: `sfp_liquidity_combo` and `rejection` are ids in `indicators_catalog`
exactly as `ema10` is, and `chart_service` resolves their dependencies from
the same set. Splitting them here would invent a distinction the renderer does
not have.

Ids are **not** validated against the catalog on save. A template outlives the
catalog it was written against -- an indicator can be renamed or removed -- and
refusing to load a template because one of its twenty ids no longer exists
would be worse than dropping that id. `chart_service` already ignores unknown
ids, so a stale template degrades rather than breaks; `unknown_ids` reports
what was skipped so the UI can say so.

Deliberately no backup-on-write, and not in `portfolio.db`: this is
UI-preference data in the same category as `cards_db` and `annotations_db`,
not financial records. See `annotations_db` for the full argument.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "chart_templates.db"

MAX_NAME_LENGTH = 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TemplatesDB:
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
                CREATE TABLE IF NOT EXISTS chart_templates (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    ktype TEXT NOT NULL,
                    indicator_ktype TEXT NOT NULL DEFAULT '',
                    lookback_days INTEGER NOT NULL,
                    indicators_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            # Names are how a template is chosen from a menu, so two with the
            # same name is a usability bug rather than a data one. Enforced in
            # the schema so it cannot be got round by a second writer.
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_templates_name"
                " ON chart_templates(name COLLATE NOCASE)"
            )

    @staticmethod
    def _row(row: sqlite3.Row) -> dict:
        out = dict(row)
        out["indicators"] = json.loads(out.pop("indicators_json"))
        return out

    def list(self) -> list[dict]:
        """Every template, newest first.

        Newest rather than alphabetical: the one you just saved is the one you
        are most likely to want next, and a list short enough to scan does not
        need sorting by name.
        """
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chart_templates ORDER BY updated_at DESC, name"
            ).fetchall()
        return [self._row(r) for r in rows]

    def get(self, template_id: str) -> dict | None:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM chart_templates WHERE id = ?", (template_id,)
            ).fetchone()
        return self._row(row) if row else None

    def create(
        self,
        template_id: str,
        name: str,
        *,
        ktype: str,
        lookback_days: int,
        indicators: list[str],
        indicator_ktype: str = "",
    ) -> dict:
        """Save a template. Raises ValueError on a blank or duplicate name."""
        name = (name or "").strip()
        if not name:
            raise ValueError("a template needs a name")
        if len(name) > MAX_NAME_LENGTH:
            raise ValueError(f"name is longer than {MAX_NAME_LENGTH} characters")

        # Duplicates are removed but order is kept: the indicator panel shows
        # them in catalog order anyway, and preserving what was saved makes a
        # round trip through the API return what went in.
        seen, ordered = set(), []
        for item in indicators or []:
            if item not in seen:
                seen.add(item)
                ordered.append(item)

        stamp = _now()
        try:
            with self._get_conn() as conn:
                conn.execute(
                    """
                    INSERT INTO chart_templates (
                        id, name, ktype, indicator_ktype, lookback_days,
                        indicators_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (template_id, name, ktype, indicator_ktype, lookback_days,
                     json.dumps(ordered), stamp, stamp),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"a template named {name!r} already exists") from exc

        return {
            "id": template_id, "name": name, "ktype": ktype,
            "indicator_ktype": indicator_ktype, "lookback_days": lookback_days,
            "indicators": ordered, "created_at": stamp, "updated_at": stamp,
        }

    def update(self, template_id: str, **fields) -> bool:
        """Rename a template, or overwrite it with a different chart's setup."""
        allowed = {"name", "ktype", "indicator_ktype", "lookback_days", "indicators"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown template field(s): {sorted(unknown)}")
        if not fields:
            return True

        if "name" in fields:
            fields["name"] = str(fields["name"]).strip()
            if not fields["name"]:
                raise ValueError("a template needs a name")
            if len(fields["name"]) > MAX_NAME_LENGTH:
                raise ValueError(f"name is longer than {MAX_NAME_LENGTH} characters")
        if "indicators" in fields:
            fields["indicators_json"] = json.dumps(list(fields.pop("indicators")))

        # Key names come from the allowlist above, never from the caller, so
        # interpolating them into the SET clause is safe; values stay bound.
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        try:
            with self._get_conn() as conn:
                cursor = conn.execute(
                    f"UPDATE chart_templates SET {set_clause}, updated_at = ? WHERE id = ?",
                    (*fields.values(), _now(), template_id),
                )
                return cursor.rowcount > 0
        except sqlite3.IntegrityError as exc:
            raise ValueError("a template with that name already exists") from exc

    def delete(self, template_id: str) -> bool:
        with self._get_conn() as conn:
            cursor = conn.execute("DELETE FROM chart_templates WHERE id = ?", (template_id,))
            return cursor.rowcount > 0

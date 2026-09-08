"""SQLite storage for research done on the Analysis page.

Every research-mode answer is kept, keyed by ticker, so the next question
about that name starts from what was already established rather than from
nothing. The Claude CLI session is torn down after a few idle minutes and each
browser reload starts a fresh conversation; without this, work done on Monday
is simply gone by Tuesday.

**A note is a record of past reasoning, not a measurement, and the difference
is the whole design.** "ZIP is distributing, price 2.34" was true of the day
it was written and may be nonsense a month later. So every row stores the
price at the time, and `format_for_context` reports how far price has moved
since -- a conclusion drawn at 3.05 reads differently when the stock is at
2.34, and the model is told to treat the live MEASURED blocks as ground truth
wherever the two disagree.

Answers are stored whole and truncated only on the way into a prompt. The
research prompt tells Claude to lead with the answer, so the head of the text
is the conclusion and cutting from the front keeps the part worth keeping.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "research_notes.db"

# What goes into a prompt, not what is kept. The stored answer is whole; these
# bound the slice of it that rides along with the next question, because the
# research context is already long and prior notes must not crowd out the
# measurements they are supposed to be read against.
CONTEXT_NOTE_LIMIT = 6
CONTEXT_ANSWER_CHARS = 700


class ResearchDB:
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
                CREATE TABLE IF NOT EXISTS research_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    asked_at TEXT NOT NULL,
                    -- Close at the time of asking. A conclusion is only
                    -- readable later against the price it was drawn at.
                    price_at_ask REAL,
                    -- Pinned notes survive the recency cut. Without this the
                    -- one conclusion worth keeping is pushed out of context
                    -- by six throwaway questions.
                    pinned INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_research_symbol ON research_notes(symbol, asked_at DESC)"
            )

    def add(
        self,
        symbol: str,
        question: str,
        answer: str,
        *,
        price_at_ask: float | None = None,
    ) -> int | None:
        """Store one exchange. Returns the row id, or None if it was not kept.

        Refuses anything without a symbol, a question and an answer: a note
        that cannot be keyed to a ticker can never be retrieved, and a blank
        answer is a failed turn rather than research.
        """
        symbol = (symbol or "").strip().upper()
        question = (question or "").strip()
        answer = (answer or "").strip()
        if not symbol or not question or not answer:
            return None

        with self._get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO research_notes (symbol, question, answer, asked_at, price_at_ask)"
                " VALUES (?, ?, ?, ?, ?)",
                (symbol, question, answer, datetime.now(timezone.utc).isoformat(), price_at_ask),
            )
            return int(cur.lastrowid)

    def list(self, symbol: str, *, limit: int = 50) -> list[dict]:
        """Notes for one ticker, newest first."""
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_notes WHERE symbol = ? ORDER BY asked_at DESC LIMIT ?",
                ((symbol or "").strip().upper(), limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def for_context(self, symbol: str, *, limit: int = CONTEXT_NOTE_LIMIT) -> list[dict]:
        """The notes worth carrying into the next question, oldest first.

        Pinned first, then most recent -- so curation beats recency, and a
        burst of quick questions cannot evict the conclusion that mattered.
        Returned oldest-first because that is how the story reads.
        """
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM research_notes WHERE symbol = ?"
                " ORDER BY pinned DESC, asked_at DESC LIMIT ?",
                ((symbol or "").strip().upper(), limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def set_pinned(self, note_id: int, pinned: bool) -> bool:
        with self._get_conn() as conn:
            cur = conn.execute(
                "UPDATE research_notes SET pinned = ? WHERE id = ?",
                (1 if pinned else 0, note_id),
            )
            return cur.rowcount > 0

    def delete(self, note_id: int) -> bool:
        with self._get_conn() as conn:
            cur = conn.execute("DELETE FROM research_notes WHERE id = ?", (note_id,))
            return cur.rowcount > 0

    def clear(self, symbol: str) -> int:
        with self._get_conn() as conn:
            cur = conn.execute(
                "DELETE FROM research_notes WHERE symbol = ?", ((symbol or "").strip().upper(),)
            )
            return cur.rowcount

    def count(self, symbol: str) -> int:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM research_notes WHERE symbol = ?",
                ((symbol or "").strip().upper(),),
            ).fetchone()
        return int(row["n"])


def _age(asked_at: str) -> str:
    try:
        when = datetime.fromisoformat(asked_at)
    except ValueError:
        return "at an unknown time"
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    days = (datetime.now(timezone.utc) - when).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    return f"{days} days ago"


def format_for_context(notes: list[dict], *, last_price: float | None = None) -> list[str]:
    """Prior research as prompt lines, or `[]` when there is none.

    Each note carries its age and, when both prices are known, how far the
    stock has moved since -- the single fact that decides whether an old
    conclusion is still about the same situation. A note written 30% ago is a
    different animal from one written yesterday, and nothing else in the
    context says so.
    """
    if not notes:
        return []

    out = [
        "PRIOR RESEARCH on this ticker (your own earlier answers, saved from"
        " this page). This is a record of past reasoning, NOT a measurement:"
        " it was true of the day it was written and the measured blocks above"
        " are ground truth wherever they disagree. Build on it, correct it"
        " where the data has moved, and say which you are doing:"
    ]
    for note in notes:
        head = [f"  [{_age(note['asked_at'])}"]
        price_then = note.get("price_at_ask")
        if price_then:
            head.append(f", price was {price_then:.4f}")
            if last_price:
                move = (last_price - price_then) / price_then * 100
                head.append(f" -- {move:+.1f}% since")
        if note.get("pinned"):
            head.append(", PINNED")
        head.append("]")
        out.append("".join(head))
        out.append(f"    asked: {note['question'].strip()[:300]}")

        answer = note["answer"].strip()
        if len(answer) > CONTEXT_ANSWER_CHARS:
            answer = answer[:CONTEXT_ANSWER_CHARS].rstrip() + " […truncated]"
        for line in answer.splitlines():
            if line.strip():
                out.append(f"    {line.strip()}")
    return out

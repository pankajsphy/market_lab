"""Cached research from the Analysis page.

What these pin is the boundary between a note and a measurement. A cached
answer is past reasoning that may have been overtaken; the storage layer's job
is to keep enough with it -- age, the price it was written at, the move since
-- that a reader can tell.
"""

from datetime import datetime, timedelta, timezone

import pytest

from market_lab.dashboard_api.research_db import (
    CONTEXT_ANSWER_CHARS,
    ResearchDB,
    format_for_context,
)


@pytest.fixture
def db(tmp_path):
    return ResearchDB(db_path=str(tmp_path / "research.db"))


def _ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


# ------------------------------------------------------------------ storing
def test_a_note_round_trips(db):
    db.add("ZIP.AX", "is big money accumulating?", "No -- distribution since 20 Aug.",
           price_at_ask=2.345)

    notes = db.list("ZIP.AX")

    assert len(notes) == 1
    assert notes[0]["question"] == "is big money accumulating?"
    assert notes[0]["price_at_ask"] == pytest.approx(2.345)
    assert notes[0]["pinned"] == 0


def test_the_symbol_is_normalised_so_case_cannot_split_a_ticker(db):
    db.add("zip.ax", "q", "a")

    assert db.count("ZIP.AX") == 1


def test_a_note_without_a_symbol_question_or_answer_is_refused(db):
    """A note that cannot be keyed to a ticker can never be retrieved, and a
    blank answer is a failed turn rather than research.
    """
    assert db.add("", "q", "a") is None
    assert db.add("ZIP.AX", "  ", "a") is None
    assert db.add("ZIP.AX", "q", "") is None
    assert db.count("ZIP.AX") == 0


def test_notes_are_scoped_to_their_ticker(db):
    db.add("ZIP.AX", "q", "a")
    db.add("AAPL", "q", "a")

    assert db.count("ZIP.AX") == 1
    assert [n["symbol"] for n in db.list("AAPL")] == ["AAPL"]


# ----------------------------------------------------------------- choosing
def test_the_context_selection_is_oldest_first(db):
    """The notes read as a story, and a story runs forwards."""
    for i in range(3):
        db.add("ZIP.AX", f"q{i}", f"a{i}")

    assert [n["question"] for n in db.for_context("ZIP.AX")] == ["q0", "q1", "q2"]


def test_a_pinned_note_survives_a_run_of_newer_ones(db):
    """Otherwise the one conclusion worth keeping is evicted by six throwaway
    questions.
    """
    keeper = db.add("ZIP.AX", "the conclusion", "distribution")
    db.set_pinned(keeper, True)
    for i in range(10):
        db.add("ZIP.AX", f"throwaway {i}", "…")

    chosen = db.for_context("ZIP.AX", limit=3)

    assert "the conclusion" in [n["question"] for n in chosen]
    assert len(chosen) == 3


def test_pinning_and_deleting_report_whether_they_matched(db):
    note_id = db.add("ZIP.AX", "q", "a")

    assert db.set_pinned(note_id, True) is True
    assert db.set_pinned(999_999, True) is False
    assert db.delete(note_id) is True
    assert db.delete(note_id) is False


def test_clearing_a_ticker_leaves_the_others_alone(db):
    db.add("ZIP.AX", "q", "a")
    db.add("AAPL", "q", "a")

    assert db.clear("ZIP.AX") == 1
    assert db.count("AAPL") == 1


# ---------------------------------------------------------------- formatting
def test_no_notes_produce_no_block():
    """Silence, not a "nothing cached" line -- an unasked ticker should not
    invite the model to invent continuity.
    """
    assert format_for_context([]) == []


def test_the_block_says_it_is_reasoning_rather_than_measurement():
    body = "\n".join(format_for_context([
        {"asked_at": _ago(1), "question": "q", "answer": "a", "price_at_ask": None, "pinned": 0},
    ]))

    assert "NOT a measurement" in body
    assert "ground truth" in body


def test_the_move_since_the_note_is_stated(db):
    """The one fact that decides whether an old conclusion is still about the
    same situation.
    """
    body = "\n".join(format_for_context(
        [{"asked_at": _ago(20), "question": "q", "answer": "a", "price_at_ask": 3.05, "pinned": 0}],
        last_price=2.345,
    ))

    assert "price was 3.0500" in body
    assert "-23.1% since" in body


def test_the_move_is_omitted_when_a_price_is_missing():
    """A note stored when the price fetch failed keeps everything else rather
    than being dropped or reporting a fabricated move.
    """
    body = "\n".join(format_for_context(
        [{"asked_at": _ago(2), "question": "q", "answer": "a", "price_at_ask": None, "pinned": 0}],
        last_price=2.345,
    ))

    assert "since" not in body
    assert "asked: q" in body


def test_ages_are_relative_and_readable():
    notes = [
        {"asked_at": _ago(0), "question": "a", "answer": "x", "price_at_ask": None, "pinned": 0},
        {"asked_at": _ago(1), "question": "b", "answer": "x", "price_at_ask": None, "pinned": 0},
        {"asked_at": _ago(9), "question": "c", "answer": "x", "price_at_ask": None, "pinned": 0},
    ]

    body = "\n".join(format_for_context(notes))

    assert "[today" in body and "[yesterday" in body and "[9 days ago" in body


def test_a_long_answer_is_truncated_from_the_front():
    """The research prompt tells Claude to lead with the answer, so the head
    of the text is the conclusion -- cutting from the front keeps the part
    worth keeping.
    """
    answer = "THE CONCLUSION. " + ("filler " * 400)
    body = "\n".join(format_for_context(
        [{"asked_at": _ago(1), "question": "q", "answer": answer, "price_at_ask": None, "pinned": 0}],
    ))

    assert "THE CONCLUSION." in body
    assert "truncated" in body
    assert len(body) < len(answer)


def test_the_stored_answer_is_never_truncated(db):
    """Truncation bounds a prompt. What is kept on disk stays whole."""
    answer = "x" * (CONTEXT_ANSWER_CHARS * 3)
    db.add("ZIP.AX", "q", answer)

    assert len(db.list("ZIP.AX")[0]["answer"]) == len(answer)


def test_a_pinned_note_is_marked_in_the_block():
    body = "\n".join(format_for_context(
        [{"asked_at": _ago(1), "question": "q", "answer": "a", "price_at_ask": None, "pinned": 1}],
    ))

    assert "PINNED" in body

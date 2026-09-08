"""Caching a research answer as it streams, and curating what was cached.

The behaviour worth pinning is what is *not* saved. A chart-panel answer, an
answer with no ticker, and above all a turn that errored: a half-streamed
answer stored as research would be fed back into every later question about
that name.
"""

import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import claude_routes
from market_lab.dashboard_api.app import app
from market_lab.dashboard_api.research_db import ResearchDB

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db = ResearchDB(db_path=str(tmp_path / "research.db"))
    monkeypatch.setattr(claude_routes, "research_db", db)
    monkeypatch.setattr(claude_routes, "cli_available", lambda: True)
    monkeypatch.setattr(claude_routes, "_last_close", lambda symbol: 2.345)
    # The context is expensive and irrelevant here.
    monkeypatch.setattr(claude_routes, "_research", lambda symbol: ["(context)"])
    monkeypatch.setattr(claude_routes, "_measured", lambda *a, **k: ["(measured)"])
    return db


def _stream(*events):
    def _ask(prompt, session_id=None, mode="chart"):
        yield {"type": "session", "session_id": "s1"}
        yield from events

    return _ask


def _answer(text):
    return _stream({"type": "text", "text": text}, {"type": "done"})


def test_a_research_answer_is_cached(monkeypatch, isolated_db):
    monkeypatch.setattr(claude_routes.bridge, "ask", _answer("No -- distribution since 20 Aug."))

    client.post("/api/claude/ask", json={
        "question": "is big money accumulating?", "mode": "research", "symbol": "ZIP.AX",
    })

    notes = isolated_db.list("ZIP.AX")
    assert len(notes) == 1
    assert notes[0]["answer"] == "No -- distribution since 20 Aug."
    assert notes[0]["price_at_ask"] == pytest.approx(2.345)


def test_streamed_chunks_are_reassembled(monkeypatch, isolated_db):
    monkeypatch.setattr(claude_routes.bridge, "ask", _stream(
        {"type": "text", "text": "Short "},
        {"type": "text", "text": "interest is "},
        {"type": "text", "text": "12.5%."},
        {"type": "done"},
    ))

    client.post("/api/claude/ask", json={
        "question": "q", "mode": "research", "symbol": "ZIP.AX"})

    assert isolated_db.list("ZIP.AX")[0]["answer"] == "Short interest is 12.5%."


def test_a_turn_that_errored_is_never_cached(monkeypatch, isolated_db):
    """A half-streamed answer stored as research would be fed back into every
    later question about the ticker.
    """
    monkeypatch.setattr(claude_routes.bridge, "ask", _stream(
        {"type": "text", "text": "Short interest is"},
        {"type": "error", "error": "the claude session ended unexpectedly"},
    ))

    client.post("/api/claude/ask", json={
        "question": "q", "mode": "research", "symbol": "ZIP.AX"})

    assert isolated_db.count("ZIP.AX") == 0


def test_a_chart_panel_answer_is_not_research(monkeypatch, isolated_db):
    """The chart panel asks about the candles on screen, which is a different
    kind of question and does not accumulate.
    """
    monkeypatch.setattr(claude_routes.bridge, "ask", _answer("The wick swept the highs."))

    client.post("/api/claude/ask", json={
        "question": "q", "mode": "chart", "symbol": "ZIP.AX"})

    assert isolated_db.count("ZIP.AX") == 0


def test_an_answer_with_no_ticker_is_not_cached(monkeypatch, isolated_db):
    """Nothing to key it to, so nothing could ever retrieve it."""
    monkeypatch.setattr(claude_routes.bridge, "ask", _answer("Generally speaking…"))

    client.post("/api/claude/ask", json={"question": "q", "mode": "research"})

    assert isolated_db.list("")== []


def test_a_storage_failure_does_not_break_the_answer(monkeypatch, isolated_db):
    """The user's answer already streamed. Losing the cache write is a
    footnote; failing the request over it is not.
    """
    def _boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(claude_routes.bridge, "ask", _answer("An answer."))
    monkeypatch.setattr(isolated_db, "add", _boom)

    res = client.post("/api/claude/ask", json={
        "question": "q", "mode": "research", "symbol": "ZIP.AX"})

    assert res.status_code == 200
    assert "An answer." in res.text


# ------------------------------------------------------------------- curation
def test_notes_can_be_listed_pinned_and_deleted(isolated_db):
    note_id = isolated_db.add("ZIP.AX", "q", "a", price_at_ask=2.3)

    listed = client.get("/api/claude/research-notes", params={"symbol": "ZIP.AX"}).json()
    assert listed["count"] == 1
    assert listed["notes"][0]["question"] == "q"

    assert client.patch(f"/api/claude/research-notes/{note_id}",
                        params={"pinned": True}).json()["pinned"] is True
    assert isolated_db.list("ZIP.AX")[0]["pinned"] == 1

    assert client.delete(f"/api/claude/research-notes/{note_id}").status_code == 200
    assert isolated_db.count("ZIP.AX") == 0


def test_curating_a_missing_note_is_a_404(isolated_db):
    assert client.delete("/api/claude/research-notes/999999").status_code == 404
    assert client.patch("/api/claude/research-notes/999999",
                        params={"pinned": True}).status_code == 404


def test_a_ticker_can_be_cleared(isolated_db):
    for i in range(3):
        isolated_db.add("ZIP.AX", f"q{i}", "a")

    body = client.request("DELETE", "/api/claude/research-notes",
                          params={"symbol": "ZIP.AX"}).json()

    assert body["deleted"] == 3
    assert isolated_db.count("ZIP.AX") == 0


def test_listing_requires_a_symbol():
    assert client.get("/api/claude/research-notes", params={"symbol": " "}).status_code == 400

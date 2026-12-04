"""Swing plans: storage, writing one (saved only when the turn succeeded), and
the refresh queue."""

import time

import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import swing_routes as sr
from market_lab.dashboard_api.app import app
from market_lab.dashboard_api.swing_plans_db import SwingPlansDB

PROFILE = {"session": "2026-12-03", "price": 2.85, "decimals": 2}
TEXT = "# PLS.AX | Basing under a falling 50-day\n\n## 1. Key levels\n..."


@pytest.fixture
def db(tmp_path, monkeypatch):
    store = SwingPlansDB(tmp_path / "plans.db")
    monkeypatch.setattr(sr, "plans_db", store)
    return store


def _fake_writer(monkeypatch, events):
    monkeypatch.setattr(sr, "cli_available", lambda: True)
    monkeypatch.setattr(sr, "measure", lambda s: (dict(PROFILE), "the S&P/ASX 200"))
    monkeypatch.setattr(sr, "context", lambda s, p, m: ["swing profile: ..."])
    seen = {}

    def ask(prompt, *, session_id, mode):
        seen.update(prompt=prompt, session_id=session_id, mode=mode)
        yield from events

    monkeypatch.setattr(sr.bridge, "ask", ask)
    return seen


def test_db_keeps_every_plan_and_lists_the_latest_per_symbol(db):
    first = db.add("PLS.AX", TEXT, PROFILE)
    second = db.add("PLS.AX", TEXT.replace("Basing", "Breaking"), {**PROFILE, "session": "2026-12-04"})
    db.add("LTR.AX", "# LTR.AX | Distribution", PROFILE)
    latest = {p["symbol"]: p for p in db.latest()}
    assert latest["PLS.AX"]["id"] == second and latest["PLS.AX"]["title"] == "PLS.AX | Breaking under a falling 50-day"
    assert [p["id"] for p in db.history("PLS.AX")] == [second, first]
    assert db.get(first)["profile"]["session"] == "2026-12-03"
    assert db.delete(first) and db.get(first) is None


def test_write_plan_saves_a_successful_turn_in_a_fresh_swing_session(db, monkeypatch):
    seen = _fake_writer(monkeypatch, [{"type": "text", "text": TEXT}, {"type": "done", "duration_ms": 900}])
    result = sr.write_plan("pls.ax")
    assert result.saved and result.title == "PLS.AX | Basing under a falling 50-day"
    assert seen["mode"] == "swing" and seen["session_id"] is None
    assert "CONTEXT (swing plan for PLS.AX" in seen["prompt"]
    assert db.get(result.plan_id)["duration_ms"] == 900


def test_a_failed_turn_is_not_saved(db, monkeypatch):
    _fake_writer(monkeypatch, [{"type": "text", "text": "# half"}, {"type": "done", "is_error": True}])
    result = sr.write_plan("PLS.AX")
    assert not result.saved and db.latest() == []


def test_no_price_history_is_reported_not_raised(db, monkeypatch):
    monkeypatch.setattr(sr, "cli_available", lambda: True)

    def broken(symbol):
        raise ValueError("only 12 completed sessions")

    monkeypatch.setattr(sr, "measure", broken)
    result = sr.write_plan("NEW.AX")
    assert not result.saved and "12 completed sessions" in result.error


def test_refresh_queues_and_writes_each_ticker_once(db, monkeypatch):
    written = []
    monkeypatch.setattr(sr, "cli_available", lambda: True)
    monkeypatch.setattr(sr, "write_plan", lambda s: (written.append(s), sr.PlanResult(s, True, plan_id=1, title=s))[1])
    client = TestClient(app)
    state = client.post("/api/swing/refresh", json={"symbols": ["pls.ax", "PLS.AX", "ltr.ax"]}).json()
    assert state["running"]
    for _ in range(100):
        if not client.get("/api/swing/refresh").json()["running"]:
            break
        time.sleep(0.02)
    state = client.get("/api/swing/refresh").json()
    assert written == ["PLS.AX", "LTR.AX"]
    assert [d["symbol"] for d in state["done"]] == ["PLS.AX", "LTR.AX"] and not state["failed"]


def test_refresh_without_the_cli_is_refused(monkeypatch):
    monkeypatch.setattr(sr, "cli_available", lambda: False)
    assert TestClient(app).post("/api/swing/refresh", json={"symbols": ["PLS.AX"]}).status_code == 503


def test_plans_route_lists_plans_universe_and_job(db, monkeypatch):
    db.add("PLS.AX", TEXT, PROFILE)
    monkeypatch.setattr(sr, "universe", lambda: ["PLS.AX", "ZIP.AX"])
    body = TestClient(app).get("/api/swing/plans").json()
    assert body["universe"] == ["PLS.AX", "ZIP.AX"] and body["plans"][0]["symbol"] == "PLS.AX"
    assert "running" in body["job"]

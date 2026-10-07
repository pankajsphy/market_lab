"""The /api/tasks and /api/runs routes, end to end on a temp database."""

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from market_lab.dashboard_api.app import app
from market_lab.tasks import kinds as kinds_mod
from market_lab.tasks import scheduler as scheduler_mod
from market_lab.tasks.db import TaskDB
from market_lab.tasks.kinds import Kind, Outcome
from market_lab.tasks.scheduler import Scheduler


class FakeParams(BaseModel):
    value: int = 1


@pytest.fixture
def sched(tmp_path, monkeypatch):
    s = Scheduler(TaskDB(tmp_path / "tasks.db"))
    monkeypatch.setattr(scheduler_mod, "_scheduler", s)
    monkeypatch.setitem(kinds_mod.KINDS, "fake", Kind(
        name="fake", label="Fake", summary="", params_model=FakeParams,
        run=lambda p, c: Outcome("succeeded", f"ran {p.value}", breached=False),
        describe=lambda p: f"fake {p.value}", default_schedule={"type": "interval", "minutes": 60},
        dry_run_note="", raises_alerts=False))
    return s


@pytest.fixture
def client(sched):
    return TestClient(app)


def test_full_flow(client, sched):
    created = client.post("/api/tasks", json={"name": "Nightly", "kind": "fake", "params": {"value": 4}})
    assert created.status_code == 201
    task = created.json()
    assert task["what"] == "fake 4" and task["schedule_text"] == "every 1h"

    assert client.post(f"/api/tasks/{task['id']}/enable").status_code == 409
    assert client.post(f"/api/tasks/{task['id']}/review", json={"checksum": "nope"}).status_code == 409
    assert client.post(f"/api/tasks/{task['id']}/review", json={"checksum": task["checksum"]}).status_code == 200

    queued = client.post(f"/api/tasks/{task['id']}/dry-run")
    assert queued.status_code == 202
    sched.work_one()
    run = client.get(f"/api/runs/{queued.json()['run_id']}").json()
    assert run["status"] == "succeeded" and run["summary"] == "ran 4"

    enabled = client.post(f"/api/tasks/{task['id']}/enable").json()
    assert enabled["enabled"] and enabled["gates"] == {"reviewed": True, "dry_run": True, "active_is_current": True}

    listing = client.get("/api/tasks").json()
    assert listing["stats"]["enabled"] == 1 and listing["stats"]["next_run_at"]

    detail = client.get(f"/api/tasks/{task['id']}").json()
    assert [a["action"] for a in detail["audit"]][-1] == "created"
    assert len(detail["recent_runs"]) == 1 and detail["versions"][0]["version"] == 1

    stale = client.put(f"/api/tasks/{task['id']}", json={
        "expectedVersion": 0, "params": {}, "schedule": {"type": "interval", "minutes": 60}})
    assert stale.status_code == 409

    assert client.post(f"/api/tasks/{task['id']}/pause").json()["enabled"] is False
    assert client.delete(f"/api/tasks/{task['id']}").status_code == 200
    assert client.get(f"/api/tasks/{task['id']}").status_code == 404


def test_invalid_definitions_are_422(client):
    assert client.post("/api/tasks", json={"name": "x", "kind": "nope", "params": {}}).status_code == 422
    bad = client.post("/api/tasks", json={"name": "x", "kind": "fake", "params": {},
                                          "schedule": {"type": "interval", "minutes": 1}})
    assert bad.status_code == 422 and "schedule" in bad.json()["detail"]


def test_preview_lists_next_runs(client):
    body = client.post("/api/tasks/preview", json={"kind": "level_watch", "params": {
        "symbol": "aapl", "level": 180, "direction": "below", "rule": "trade"}}).json()
    assert body["what"] == "AAPL: alert on a 15min trade below 180"
    assert len(body["next_runs"]) == 3
    assert body["schedule_text"].startswith("every 30 min")


def test_kinds_and_health(client):
    names = {k["name"] for k in client.get("/api/tasks/kinds").json()}
    assert {"refresh_option_marks", "level_watch"} <= names
    health = client.get("/api/tasks/health").json()
    assert health["leader"] is False and health["healthy"] is False and health["queued"] == 0


def test_replay_only_for_level_watch(client, sched):
    task = client.post("/api/tasks", json={"name": "x", "kind": "fake", "params": {}}).json()
    run_id = client.post(f"/api/tasks/{task['id']}/dry-run").json()["run_id"]
    sched.work_one()
    assert client.post(f"/api/runs/{run_id}/replay").status_code == 422

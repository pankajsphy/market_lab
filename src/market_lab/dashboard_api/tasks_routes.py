"""Tasks and runs over HTTP.

Thin: every rule lives in `tasks.service`, which raises `ServiceError` with
the status to return. 409 means the gate or a concurrent edit said no; 422
means the definition itself is invalid. Everything here reads the database
the scheduler uses, so the UI and the worker can never disagree about which
file is the record.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from market_lab.tasks import service
from market_lab.tasks.db import now
from market_lab.tasks.kinds import get_kind, replay_level_watch
from market_lab.tasks.scheduler import get_scheduler
from market_lab.tasks.schedule import describe, next_run_after, parse_schedule

router = APIRouter()


def _db():
    return get_scheduler().db


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.ServiceError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:   # unknown kind, from get_kind
        raise HTTPException(422, str(exc)) from exc


class CreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    schedule: dict[str, Any] | None = None
    description: str = Field("", max_length=1000)


class SaveBody(BaseModel):
    expectedVersion: int
    params: dict[str, Any]
    schedule: dict[str, Any]
    name: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=1000)


class PreviewBody(BaseModel):
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    schedule: dict[str, Any] | None = None


class ReviewBody(BaseModel):
    checksum: str


# ------------------------------------------------------------------ catalogue


@router.get("/api/tasks/kinds")
def kinds() -> list[dict]:
    return service.kinds_catalogue()


@router.get("/api/tasks/health")
def health() -> dict:
    scheduler = get_scheduler()
    body = scheduler.health()
    with scheduler.db.connect() as conn:
        counts = conn.execute(
            "SELECT"
            " (SELECT COUNT(*) FROM runs WHERE status = 'queued') AS queued,"
            " (SELECT COUNT(*) FROM alerts WHERE state = 'open') AS open_alerts,"
            " (SELECT MIN(next_run_at) FROM tasks WHERE enabled = 1) AS next_run_at"
        ).fetchone()
    body.update(dict(counts))
    return body


@router.post("/api/tasks/preview")
def preview(body: PreviewBody) -> dict:
    """What a draft would do and when, before it is saved -- the builder's right-hand panel."""
    kind = _call(get_kind, body.kind)
    schedule_raw = body.schedule or kind.default_schedule
    params, schedule_clean = _call(service._validate, body.kind, body.params, schedule_raw)
    schedule = parse_schedule(schedule_clean)
    upcoming, cursor = [], now()
    for _ in range(3):
        cursor = next_run_after(schedule, cursor)
        upcoming.append(cursor.isoformat())
    return {
        "what": kind.describe(kind.params_model.model_validate(params)),
        "schedule_text": describe(schedule),
        "next_runs": upcoming,
        "params": params,
        "schedule": schedule_clean,
    }


# ---------------------------------------------------------------- tasks


@router.get("/api/tasks")
def list_tasks() -> dict:
    tasks = service.list_tasks(_db())
    return {
        "tasks": tasks,
        "stats": {
            "total": len(tasks),
            "enabled": sum(1 for t in tasks if t["enabled"]),
            "open_alerts": sum(t["open_alerts"] for t in tasks),
            "failed_last_run": sum(1 for t in tasks if t["last_state"] == "failed"),
            "next_run_at": min((t["next_run_at"] for t in tasks if t["enabled"] and t["next_run_at"]),
                               default=None),
        },
    }


@router.post("/api/tasks", status_code=201)
def create_task(body: CreateBody) -> dict:
    return _call(service.create_task, _db(), name=body.name, kind=body.kind, params=body.params,
                 schedule=body.schedule, description=body.description)


@router.get("/api/tasks/alerts")
def alerts(state: str | None = "open") -> list[dict]:
    return service.list_alerts(_db(), state=state or None)


@router.get("/api/tasks/{task_id}")
def get_task(task_id: str) -> dict:
    db = _db()
    task = _call(service.get_task, db, task_id)
    task["recent_runs"] = service.list_runs(db, task_id=task_id, limit=20)
    with db.connect() as conn:
        task["versions"] = [
            dict(r) for r in conn.execute(
                "SELECT version, checksum, reviewed, validated_run_id, created_at FROM task_versions"
                " WHERE task_id = ? ORDER BY version DESC", (task_id,)
            ).fetchall()
        ]
        task["audit"] = [
            dict(r) for r in conn.execute(
                "SELECT at, action, detail FROM audit_log WHERE task_id = ? ORDER BY id DESC LIMIT 30", (task_id,)
            ).fetchall()
        ]
    return task


@router.put("/api/tasks/{task_id}")
def save_task(task_id: str, body: SaveBody) -> dict:
    return _call(service.save_version, _db(), task_id, expected_version=body.expectedVersion,
                 params=body.params, schedule=body.schedule, name=body.name, description=body.description)


@router.post("/api/tasks/{task_id}/review")
def review(task_id: str, body: ReviewBody) -> dict:
    return _call(service.review, _db(), task_id, checksum_seen=body.checksum)


@router.post("/api/tasks/{task_id}/dry-run", status_code=202)
def dry_run(task_id: str) -> dict:
    run_id = _call(service.queue_dry_run, _db(), task_id)
    return {"run_id": run_id, "scheduler_running": get_scheduler().is_leader}


@router.post("/api/tasks/{task_id}/enable")
def enable(task_id: str) -> dict:
    return _call(service.set_enabled, _db(), task_id, True)


@router.post("/api/tasks/{task_id}/pause")
def pause(task_id: str) -> dict:
    return _call(service.set_enabled, _db(), task_id, False)


@router.delete("/api/tasks/{task_id}")
def delete(task_id: str) -> dict:
    _call(service.delete_task, _db(), task_id)
    return {"deleted": task_id}


# ----------------------------------------------------------------- runs


@router.get("/api/runs")
def list_runs(task_id: str | None = None, limit: int = 100) -> list[dict]:
    return service.list_runs(_db(), task_id=task_id, limit=max(1, min(limit, 500)))


@router.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    scheduler = get_scheduler()
    run = _call(service.get_run, scheduler.db, run_id)
    if run["id"] == scheduler.current_run:
        run["progress"] = scheduler.progress
    return run


@router.post("/api/runs/{run_id}/replay")
def replay(run_id: str) -> dict:
    """Re-decide a level watch from the bars it stored, fetching nothing.

    The check that the decision is reproducible: the same inputs must give the
    same verdict, or the decision function changed underneath the history.
    """
    run = _call(service.get_run, _db(), run_id)
    if run["kind"] != "level_watch":
        raise HTTPException(422, "Only level-watch runs store the inputs needed to replay a decision.")
    if not run.get("inputs") or "bars" not in run["inputs"]:
        raise HTTPException(422, "This run stored no bars, so there is nothing to replay.")
    decision = replay_level_watch(run["inputs"])
    stored = (run.get("result") or {}).get("breached")
    return {
        "breached": decision.breached, "bar_time": decision.bar_time, "price": decision.price,
        "reason": decision.reason, "stored_breached": stored, "matches": decision.breached == stored,
    }

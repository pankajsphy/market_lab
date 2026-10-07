"""Task lifecycle: create, edit, review, dry-run, enable, and record runs.

**The path to running on a schedule has gates, and they are cs_alerts'.**
A task is saved as version N. Version N must be *reviewed* -- bound to its
checksum, so a review means exactly those params and that schedule -- and
must have one *dry run* that completed. Only then can it be enabled, which
activates version N. Editing creates N+1 and leaves N running until N+1 has
been through the same gates. A task that runs unattended has been seen
working first.

**Concurrent edits fail loudly.** Saving needs the version the editor
loaded; if someone saved in between, the save is refused rather than
silently overwriting their change.

Every change writes the audit log in the same transaction as the change.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from pydantic import ValidationError

from market_lab.tasks.db import TaskDB, checksum, iso, new_id, now, row_to_dict
from market_lab.tasks.kinds import Outcome, get_kind, transition
from market_lab.tasks.schedule import describe, next_run_after, parse_schedule


class ServiceError(Exception):
    """A refusal with an HTTP-ish status the routes pass straight through."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _validate(kind_name: str, params: dict, schedule: dict) -> tuple[dict, dict]:
    """Params and schedule, validated and normalised -- what gets stored and hashed."""
    kind = get_kind(kind_name)
    try:
        clean_params = kind.params_model.model_validate(params).model_dump(mode="json")
    except ValidationError as exc:
        raise ServiceError(f"invalid params: {exc.errors()[0]['msg']} ({'.'.join(map(str, exc.errors()[0]['loc']))})", 422) from exc
    try:
        clean_schedule = parse_schedule(schedule).model_dump(mode="json", exclude_none=True)
    except (ValidationError, ValueError) as exc:
        msg = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
        raise ServiceError(f"invalid schedule: {msg}", 422) from exc
    return clean_params, clean_schedule


# ------------------------------------------------------------------ reading


def _decorate(task: dict) -> dict:
    """Add what the UI needs and the database does not store."""
    kind = get_kind(task["kind"])
    params = kind.params_model.model_validate(task["params"])
    task["kind_label"] = kind.label
    task["what"] = kind.describe(params)
    task["schedule_text"] = describe(parse_schedule(task["schedule"]))
    task["raises_alerts"] = kind.raises_alerts
    # The gate, spelled out, so the UI can show a checklist rather than
    # discovering a 409 when someone presses Enable.
    task["gates"] = {
        "reviewed": bool(task.get("reviewed")),
        "dry_run": bool(task.get("validated_run_id")),
        "active_is_current": task.get("active_version") == task.get("current_version"),
    }
    return task


def list_tasks(db: TaskDB) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT t.*, v.params, v.schedule, v.checksum, v.reviewed, v.validated_run_id,"
            " (SELECT COUNT(*) FROM alerts a WHERE a.task_id = t.id AND a.state = 'open') AS open_alerts"
            " FROM tasks t JOIN task_versions v ON v.task_id = t.id AND v.version = t.current_version"
            " ORDER BY t.created_at"
        ).fetchall()
    return [_decorate(row_to_dict(r)) for r in rows]


def get_task(db: TaskDB, task_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT t.*, v.params, v.schedule, v.checksum, v.reviewed, v.validated_run_id,"
            " (SELECT COUNT(*) FROM alerts a WHERE a.task_id = t.id AND a.state = 'open') AS open_alerts"
            " FROM tasks t JOIN task_versions v ON v.task_id = t.id AND v.version = t.current_version"
            " WHERE t.id = ?", (task_id,)
        ).fetchone()
    if row is None:
        raise ServiceError("no such task", 404)
    return _decorate(row_to_dict(row))


def list_runs(db: TaskDB, *, task_id: str | None = None, limit: int = 50) -> list[dict]:
    query = ("SELECT r.id, r.task_id, r.task_version, r.mode, r.scheduled_for, r.status,"
             " r.created_at, r.started_at, r.completed_at, r.summary, r.error, t.name AS task_name, t.kind"
             " FROM runs r JOIN tasks t ON t.id = r.task_id")
    params: tuple = ()
    if task_id:
        query += " WHERE r.task_id = ?"
        params = (task_id,)
    query += " ORDER BY r.created_at DESC LIMIT ?"
    with db.connect() as conn:
        return [row_to_dict(r) for r in conn.execute(query, (*params, limit)).fetchall()]


def get_run(db: TaskDB, run_id: str) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT r.*, t.name AS task_name, t.kind FROM runs r JOIN tasks t ON t.id = r.task_id WHERE r.id = ?",
            (run_id,),
        ).fetchone()
    if row is None:
        raise ServiceError("no such run", 404)
    return row_to_dict(row)


def list_alerts(db: TaskDB, *, state: str | None = "open") -> list[dict]:
    query = ("SELECT a.*, t.name AS task_name FROM alerts a JOIN tasks t ON t.id = a.task_id")
    params: tuple = ()
    if state:
        query += " WHERE a.state = ?"
        params = (state,)
    query += " ORDER BY a.opened_at DESC"
    with db.connect() as conn:
        return [row_to_dict(r) for r in conn.execute(query, params).fetchall()]


# ------------------------------------------------------------------ writing


def create_task(db: TaskDB, *, name: str, kind: str, params: dict, schedule: dict | None = None,
                description: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ServiceError("a task needs a name", 422)
    schedule = schedule or get_kind(kind).default_schedule
    clean_params, clean_schedule = _validate(kind, params, schedule)
    task_id, stamp = new_id(), iso(now())
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO tasks(id, name, kind, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, name, kind, description.strip(), stamp, stamp),
        )
        conn.execute(
            "INSERT INTO task_versions(task_id, version, params, schedule, checksum, created_at)"
            " VALUES (?, 1, ?, ?, ?, ?)",
            (task_id, json.dumps(clean_params), json.dumps(clean_schedule),
             checksum(clean_params, clean_schedule), stamp),
        )
        TaskDB.audit(conn, task_id, "created", {"kind": kind, "name": name})
    db.backup()
    return get_task(db, task_id)


def save_version(db: TaskDB, task_id: str, *, expected_version: int, params: dict, schedule: dict,
                 name: str | None = None, description: str | None = None) -> dict:
    with db.transaction() as conn:
        row = conn.execute("SELECT kind, current_version FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise ServiceError("no such task", 404)
        if row["current_version"] != expected_version:
            raise ServiceError("This task changed since you loaded it. Reload it before saving.", 409)
        clean_params, clean_schedule = _validate(row["kind"], params, schedule)
        version = row["current_version"] + 1
        conn.execute(
            "INSERT INTO task_versions(task_id, version, params, schedule, checksum, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, version, json.dumps(clean_params), json.dumps(clean_schedule),
             checksum(clean_params, clean_schedule), iso(now())),
        )
        sets, values = ["current_version = ?", "updated_at = ?"], [version, iso(now())]
        if name is not None and name.strip():
            sets.append("name = ?"); values.append(name.strip())
        if description is not None:
            sets.append("description = ?"); values.append(description.strip())
        conn.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE id = ?", (*values, task_id))
        TaskDB.audit(conn, task_id, "version_saved", {"version": version})
    db.backup()
    return get_task(db, task_id)


def review(db: TaskDB, task_id: str, *, checksum_seen: str) -> dict:
    """Mark the current version reviewed -- the version the reviewer saw.

    Bound to the checksum: if the definition changed after the page loaded,
    the review is refused, because it would approve something nobody read.
    """
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT t.current_version, v.checksum FROM tasks t JOIN task_versions v"
            " ON v.task_id = t.id AND v.version = t.current_version WHERE t.id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise ServiceError("no such task", 404)
        if row["checksum"] != checksum_seen:
            raise ServiceError("The definition changed. Review the current version.", 409)
        conn.execute("UPDATE task_versions SET reviewed = 1 WHERE task_id = ? AND version = ?",
                     (task_id, row["current_version"]))
        TaskDB.audit(conn, task_id, "reviewed", {"version": row["current_version"]})
    return get_task(db, task_id)


def queue_dry_run(db: TaskDB, task_id: str, *, as_of: dt.datetime | None = None) -> str:
    """Queue a dry run of the current version. Returns the run id."""
    run_id, stamp = new_id(), iso(now())
    with db.transaction() as conn:
        row = conn.execute("SELECT current_version FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise ServiceError("no such task", 404)
        busy = conn.execute(
            "SELECT id FROM runs WHERE task_id = ? AND status IN ('queued', 'running') LIMIT 1", (task_id,)
        ).fetchone()
        if busy:
            raise ServiceError("This task already has a run queued or in progress.", 409)
        conn.execute(
            "INSERT INTO runs(id, task_id, task_version, mode, scheduled_for, status, created_at)"
            " VALUES (?, ?, ?, 'dry_run', ?, 'queued', ?)",
            (run_id, task_id, row["current_version"], iso(as_of or now()), stamp),
        )
        TaskDB.audit(conn, task_id, "dry_run_queued", {"run_id": run_id})
    return run_id


def set_enabled(db: TaskDB, task_id: str, enabled: bool) -> dict:
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT t.*, v.reviewed, v.validated_run_id, v.schedule FROM tasks t JOIN task_versions v"
            " ON v.task_id = t.id AND v.version = t.current_version WHERE t.id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise ServiceError("no such task", 404)
        if enabled:
            if not row["reviewed"] or not row["validated_run_id"]:
                raise ServiceError("Review this version and complete a dry run before enabling it.", 409)
            first = next_run_after(parse_schedule(json.loads(row["schedule"])), now())
            if row["active_version"] is not None and row["active_version"] != row["current_version"]:
                # A different definition is taking over; an alert raised by the
                # old one is about something this version may not watch.
                conn.execute(
                    "UPDATE alerts SET state = 'superseded', resolved_at = ? WHERE task_id = ? AND state = 'open'",
                    (iso(now()), task_id),
                )
            conn.execute(
                "UPDATE tasks SET enabled = 1, active_version = current_version, next_run_at = ?,"
                " last_state = CASE WHEN last_state = 'draft' THEN 'waiting' ELSE last_state END,"
                " updated_at = ? WHERE id = ?",
                (iso(first), iso(now()), task_id),
            )
            TaskDB.audit(conn, task_id, "enabled", {"version": row["current_version"], "first_run": iso(first)})
        else:
            conn.execute("UPDATE tasks SET enabled = 0, next_run_at = NULL, updated_at = ? WHERE id = ?",
                         (iso(now()), task_id))
            TaskDB.audit(conn, task_id, "paused", {})
    db.backup()
    return get_task(db, task_id)


def delete_task(db: TaskDB, task_id: str) -> None:
    with db.transaction() as conn:
        if conn.execute("SELECT 1 FROM runs WHERE task_id = ? AND status = 'running'", (task_id,)).fetchone():
            raise ServiceError("This task is running. Pause it and wait for the run to finish.", 409)
        for table in ("alerts", "runs", "task_versions"):
            conn.execute(f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        TaskDB.audit(conn, task_id, "deleted", {})
    db.backup()


# ------------------------------------------------------------- recording


def record_outcome(db: TaskDB, run_id: str, outcome: Outcome, *, error: str | None = None) -> dict:
    """Store a finished run and apply what it means, in one transaction.

    Alerts move only for a *scheduled* run of the version that is actually
    active. A dry run, or a run of a version that has since been superseded or
    paused, is kept as history and changes nothing -- otherwise a dry run of a
    draft could open an alert about a definition nobody enabled.
    """
    with db.transaction() as conn:
        run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise ServiceError("no such run", 404)
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (run["task_id"],)).fetchone()

        conn.execute(
            "UPDATE runs SET status = ?, completed_at = ?, summary = ?, inputs = ?, result = ?, error = ?"
            " WHERE id = ?",
            (outcome.status, iso(now()), outcome.summary, json.dumps(outcome.inputs, default=str),
             json.dumps(outcome.result, default=str), error, run_id),
        )

        if run["mode"] == "dry_run":
            # Only a dry run that actually decided something proves the
            # configuration. "Could not tell" does not unlock Enable.
            if outcome.status == "succeeded":
                conn.execute("UPDATE task_versions SET validated_run_id = ? WHERE task_id = ? AND version = ?",
                             (run_id, run["task_id"], run["task_version"]))
            TaskDB.audit(conn, run["task_id"], "dry_run_finished", {"run_id": run_id, "status": outcome.status})
            return dict(run)

        live = bool(task["enabled"]) and task["active_version"] == run["task_version"]
        state = outcome.status
        if live and get_kind(task["kind"]).raises_alerts:
            alert = conn.execute(
                "SELECT * FROM alerts WHERE task_id = ? AND state = 'open' ORDER BY opened_at DESC LIMIT 1",
                (task["id"],),
            ).fetchone()
            move = transition(alert_open=alert is not None,
                              healthy_count=alert["healthy_count"] if alert else 0,
                              breached=outcome.breached)
            if move.action == "opened":
                conn.execute(
                    "INSERT INTO alerts(id, task_id, state, healthy_count, opened_run_id, last_run_id, opened_at, detail)"
                    " VALUES (?, ?, 'open', 0, ?, ?, ?, ?)",
                    (new_id(), task["id"], run_id, run_id, iso(now()),
                     json.dumps({"summary": outcome.summary, **outcome.result}, default=str)),
                )
            elif alert is not None:
                conn.execute(
                    "UPDATE alerts SET state = ?, healthy_count = ?, last_run_id = ?, resolved_at = ? WHERE id = ?",
                    ("resolved" if move.action == "resolved" else "open", move.healthy_count, run_id,
                     iso(now()) if move.action == "resolved" else None, alert["id"]),
                )
            if outcome.breached is not None:
                state = ("recovering" if move.healthy_count else "breach") if move.open else "healthy"
            TaskDB.audit(conn, task["id"], f"alert_{move.action}" if move.action else "evaluated",
                         {"run_id": run_id, "reason": move.reason})
        if live:
            conn.execute("UPDATE tasks SET last_state = ?, last_run_id = ? WHERE id = ?",
                         (state, run_id, task["id"]))
        return dict(run)


# --------------------------------------------------------------- catalogue


def kinds_catalogue() -> list[dict[str, Any]]:
    """Every kind with its params schema, so the UI hardcodes nothing."""
    from market_lab.tasks.kinds import KINDS

    return [
        {
            "name": k.name, "label": k.label, "summary": k.summary,
            "params_schema": k.params_model.model_json_schema(),
            # Defaults the schema cannot carry: a `default_factory` list has
            # no "default" in JSON Schema, so the builder would start it empty.
            "default_params": {
                name: f.get_default(call_default_factory=True)
                for name, f in k.params_model.model_fields.items() if not f.is_required()
            },
            "default_schedule": k.default_schedule,
            "default_schedule_text": describe(parse_schedule(k.default_schedule)),
            "dry_run_note": k.dry_run_note,
            "raises_alerts": k.raises_alerts,
        }
        for k in KINDS.values()
    ]


__all__ = [
    "ServiceError", "create_task", "save_version", "review", "queue_dry_run", "set_enabled",
    "delete_task", "record_outcome", "list_tasks", "get_task", "list_runs", "get_run",
    "list_alerts", "kinds_catalogue",
]

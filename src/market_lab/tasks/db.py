"""Storage for tasks, their versions, and their runs.

The shape is cs_alerts', translated to SQLite:

- `tasks` -- identity and live state: enabled, when it next runs, how the
  last run went, and two version pointers. `current_version` is the latest
  edit; `active_version` is what the scheduler actually runs. Editing a task
  therefore never disturbs what is running until the new version has been
  reviewed, dry-run and activated.
- `task_versions` -- immutable. Params and schedule as JSON, with a sha256
  over their canonical form so "the version I reviewed" means exactly those
  bytes.
- `runs` -- both the run history and the work queue. `scheduled_for` is the
  instant a run is evaluated *as of*, which is not when it executed: a
  missed slot runs late but still answers for its own time.
  `job_key = task:version:scheduled_for` is UNIQUE, so the same slot can
  never be queued twice however many times the enqueuer looks at it.

**SQLite, not MySQL, so two things change.** There is no `SKIP LOCKED`:
claiming a run is a conditional `UPDATE ... WHERE status='queued'` with the
rowcount checked, which is atomic in SQLite and race-free for one process.
And every operation opens its own connection with WAL and a busy timeout,
because the scheduler thread and request threads write concurrently.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "tasks.db"
_MAX_BACKUPS = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0,
    current_version INTEGER NOT NULL DEFAULT 1,
    active_version INTEGER,
    next_run_at TEXT,
    last_state TEXT NOT NULL DEFAULT 'draft',
    last_run_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS due_tasks ON tasks(enabled, next_run_at);

CREATE TABLE IF NOT EXISTS task_versions (
    task_id TEXT NOT NULL REFERENCES tasks(id),
    version INTEGER NOT NULL,
    params TEXT NOT NULL,
    schedule TEXT NOT NULL,
    checksum TEXT NOT NULL,
    reviewed INTEGER NOT NULL DEFAULT 0,
    validated_run_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, version)
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    task_version INTEGER NOT NULL,
    mode TEXT NOT NULL,
    scheduled_for TEXT NOT NULL,
    job_key TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    summary TEXT,
    inputs TEXT,
    result TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS task_runs ON runs(task_id, created_at);
CREATE INDEX IF NOT EXISTS pending_runs ON runs(status, created_at);

CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    state TEXT NOT NULL,
    healthy_count INTEGER NOT NULL DEFAULT 0,
    opened_run_id TEXT NOT NULL,
    last_run_id TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    resolved_at TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS task_alerts ON alerts(task_id, state);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    task_id TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
"""


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(moment: dt.datetime | None) -> str | None:
    return moment.astimezone(dt.timezone.utc).isoformat() if moment else None


def parse(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


def new_id() -> str:
    return uuid.uuid4().hex


def canonical(value: Any) -> Any:
    """Keys sorted at every level, so equal content hashes equally."""
    if isinstance(value, dict):
        return {k: canonical(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [canonical(v) for v in value]
    return value


def checksum(params: dict, schedule: dict) -> str:
    body = json.dumps(canonical({"params": params, "schedule": schedule}), separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


class TaskDB:
    def __init__(self, db_path: str | Path | None = None, *, max_backups: int = _MAX_BACKUPS):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.db_path.parent / "backups"
        self.max_backups = max_backups
        self._backup_seq = 0
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        # One connection per operation: the scheduler thread and the request
        # threads both write, and sqlite3 connections are not shared safely.
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """A write transaction taken up front.

        `BEGIN IMMEDIATE` acquires the write lock at the start, so a
        read-then-write sequence (check the version, then bump it) cannot be
        interleaved by another writer between the read and the write.
        """
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def backup(self) -> None:
        """Snapshot the file after a definition change.

        Not on every write: the scheduler writes run rows constantly, and
        backing up on each would churn the ring past anything useful. A task's
        definitions and approvals are what cannot be rebuilt; run rows can be.
        """
        if not self.db_path.exists():
            return
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self._backup_seq += 1
        stamp = now().strftime("%Y%m%d_%H%M%S")
        target = self.backup_dir / f"tasks_{stamp}_{self._backup_seq:06d}.db"
        with self.connect() as conn:
            # The online backup API, not a file copy: a copy taken mid-write
            # of a WAL database can miss committed pages still in the WAL.
            dest = sqlite3.connect(target)
            try:
                conn.backup(dest)
            finally:
                dest.close()
        existing = sorted(self.backup_dir.glob("tasks_*.db"))
        for stale in existing[: max(0, len(existing) - self.max_backups)]:
            stale.unlink()

    @staticmethod
    def audit(conn: sqlite3.Connection, task_id: str | None, action: str, detail: dict | None = None) -> None:
        conn.execute(
            "INSERT INTO audit_log(at, task_id, action, detail) VALUES (?, ?, ?, ?)",
            (iso(now()), task_id, action, json.dumps(detail or {})),
        )


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("params", "schedule", "inputs", "result", "detail"):
        if key in out and isinstance(out[key], str):
            try:
                out[key] = json.loads(out[key])
            except json.JSONDecodeError:
                pass
    for key in ("enabled", "reviewed"):
        if key in out and out[key] is not None:
            out[key] = bool(out[key])
    return out


def copy_db(src: Path, dst: Path) -> None:
    """Used by tests that want an isolated copy."""
    shutil.copy2(src, dst)

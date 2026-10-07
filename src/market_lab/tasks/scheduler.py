"""The worker: queue due runs, then execute one at a time.

**One loop, one worker, one run at a time.** Every kind here talks to the
same rate-limited OpenD gateway, and the screener and refresh jobs are
already one-at-a-time for that reason. Parallel runs would only make each
slower and risk the limiter refusing on behalf of the charts.

**One scheduler per database.** A lock file is taken on start; a second
backend (a `--reload` restart overlapping the old process, say) finds it
held and serves the API without scheduling, rather than both enqueueing.

**Crash recovery is conservative.** A run left `running` when the process
died has no outcome, and it becomes `failed` with that said plainly -- never
silently retried, never assumed to have worked.

**Missed slots collapse to one.** If the backend was down across several
slots, the enqueuer runs the *latest* due slot once rather than replaying
the backlog: three archives of the same session would be pointless, and
three alerts about one breach worse than that. `job_key` makes the slot
idempotent however many times the enqueuer looks at it.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import logging
import threading
import time
from pathlib import Path

from market_lab.tasks import service
from market_lab.tasks.db import TaskDB, iso, new_id, now, parse
from market_lab.tasks.kinds import Outcome, RunContext, get_kind
from market_lab.tasks.schedule import next_run_after, parse_schedule

logger = logging.getLogger(__name__)

TICK_SECONDS = 5.0
_MAX_SLOT_WALK = 5000


def latest_due_slot(schedule, scheduled: dt.datetime, current: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """(the most recent slot at or before `current`, the slot after it).

    Walks forward from the stored `next_run_at` rather than computing from
    `current`, so the grid stays anchored where it was set -- an every-30-min
    task keeps firing on its own half hours across an outage.
    """
    slot = scheduled
    following = next_run_after(schedule, slot)
    for _ in range(_MAX_SLOT_WALK):
        if following > current:
            break
        slot, following = following, next_run_after(schedule, following)
    return slot, following


class Scheduler:
    def __init__(self, db: TaskDB | None = None, *, tick_seconds: float = TICK_SECONDS):
        self.db = db or TaskDB()
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock_file = None
        # Observability, held in memory: a heartbeat written to the database
        # every tick would be a write every few seconds for no durable value.
        self.started_at: dt.datetime | None = None
        self.last_tick: dt.datetime | None = None
        self.last_error: str | None = None
        self.current_run: str | None = None
        self.progress: str | None = None
        self.is_leader = False

    # ------------------------------------------------------------ lifecycle

    def _acquire_lock(self) -> bool:
        path = Path(f"{self.db.db_path}.lock")
        handle = open(path, "a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._lock_file = handle
        return True

    def recover(self) -> int:
        """Runs a dead process left `running` become `failed`. Returns how many."""
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT id, task_id FROM runs WHERE status = 'running'").fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE runs SET status = 'failed', completed_at = ?,"
                    " error = 'The backend stopped before this run finished; it has no result.'"
                    " WHERE id = ?", (iso(now()), row["id"]),
                )
                TaskDB.audit(conn, row["task_id"], "run_interrupted", {"run_id": row["id"]})
        return len(rows)

    def start(self) -> bool:
        if not self._acquire_lock():
            logger.warning("task scheduler: another process holds the lock; this one will not schedule")
            return False
        self.is_leader = True
        recovered = self.recover()
        if recovered:
            logger.warning("task scheduler: marked %d interrupted run(s) failed", recovered)
        self.started_at = now()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="task-scheduler", daemon=True)
        self._thread.start()
        return True

    def stop(self, timeout: float = 60.0) -> None:
        """Ask the loop to stop and wait for the run in progress.

        Kinds poll `should_stop` at natural boundaries (between tickers, between
        briefs), so a long sweep ends cleanly at the next ticker instead of
        being cut mid-write. Past `timeout` the thread is abandoned -- it is a
        daemon -- and the next start marks its run failed.
        """
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)
        if self._lock_file:
            try:
                fcntl.flock(self._lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                self._lock_file.close()
                self._lock_file = None
        self.is_leader = False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
                self.last_error = None
            except Exception as exc:   # one bad tick must not end the loop
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("task scheduler tick failed")
            self._stop.wait(self.tick_seconds)

    # ----------------------------------------------------------------- work

    def tick(self) -> None:
        self.last_tick = now()
        self.enqueue_due()
        self.work_one()

    def enqueue_due(self, current: dt.datetime | None = None) -> int:
        current = current or now()
        queued = 0
        with self.db.transaction() as conn:
            tasks = conn.execute(
                "SELECT t.id, t.active_version, t.next_run_at, v.schedule FROM tasks t"
                " JOIN task_versions v ON v.task_id = t.id AND v.version = t.active_version"
                " WHERE t.enabled = 1 AND t.next_run_at IS NOT NULL AND t.next_run_at <= ?"
                " ORDER BY t.next_run_at LIMIT 20",
                (iso(current),),
            ).fetchall()
            for task in tasks:
                schedule = parse_schedule(json.loads(task["schedule"]))
                slot, following = latest_due_slot(schedule, parse(task["next_run_at"]), current)
                key = f"{task['id']}:{task['active_version']}:{iso(slot)}"
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO runs(id, task_id, task_version, mode, scheduled_for, job_key, status, created_at)"
                    " VALUES (?, ?, ?, 'scheduled', ?, ?, 'queued', ?)",
                    (new_id(), task["id"], task["active_version"], iso(slot), key, iso(current)),
                )
                queued += cursor.rowcount
                conn.execute("UPDATE tasks SET next_run_at = ? WHERE id = ?", (iso(following), task["id"]))
        return queued

    def claim(self) -> str | None:
        """Take the oldest queued run, atomically. None when there is nothing."""
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM runs WHERE status = 'queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            # Conditional, with the rowcount checked: the SQLite stand-in for
            # SKIP LOCKED. Inside BEGIN IMMEDIATE no other writer can interleave.
            claimed = conn.execute(
                "UPDATE runs SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'",
                (iso(now()), row["id"]),
            ).rowcount
            return row["id"] if claimed else None

    def work_one(self) -> str | None:
        run_id = self.claim()
        if run_id is None:
            return None
        self.current_run, self.progress = run_id, None
        try:
            self.execute(run_id)
        finally:
            self.current_run, self.progress = None, None
        return run_id

    def execute(self, run_id: str) -> None:
        with self.db.connect() as conn:
            run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            version = conn.execute(
                "SELECT v.params, t.kind FROM task_versions v JOIN tasks t ON t.id = v.task_id"
                " WHERE v.task_id = ? AND v.version = ?", (run["task_id"], run["task_version"]),
            ).fetchone()

        error = None
        started = time.monotonic()
        try:
            kind = get_kind(version["kind"])
            params = kind.params_model.model_validate(json.loads(version["params"]))
            ctx = RunContext(
                scheduled_for=parse(run["scheduled_for"]), mode=run["mode"], run_id=run_id,
                should_stop=self._stop.is_set,
                progress=lambda msg: setattr(self, "progress", msg),
            )
            outcome = kind.run(params, ctx)
        except Exception as exc:
            logger.exception("task run %s failed", run_id)
            error = f"{type(exc).__name__}: {exc}"[:2000]
            outcome = Outcome("failed", f"the run raised {type(exc).__name__}", breached=None)
        outcome.result.setdefault("duration_seconds", round(time.monotonic() - started, 1))
        service.record_outcome(self.db, run_id, outcome, error=error)

    # -------------------------------------------------------------- health

    def health(self) -> dict:
        stale = (self.last_tick is None
                 or (now() - self.last_tick).total_seconds() > max(60.0, self.tick_seconds * 6))
        return {
            "leader": self.is_leader,
            "started_at": iso(self.started_at),
            "last_tick": iso(self.last_tick),
            "healthy": self.is_leader and not stale and self.last_error is None,
            "last_error": self.last_error,
            "current_run": self.current_run,
            "progress": self.progress,
        }


_scheduler: Scheduler | None = None


def get_scheduler() -> Scheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = Scheduler()
    return _scheduler

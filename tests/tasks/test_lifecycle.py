"""The service gates and the scheduler, with a fake kind and a temp database."""

import datetime as dt

import pytest
from pydantic import BaseModel

from market_lab.tasks import kinds as kinds_mod
from market_lab.tasks import service
from market_lab.tasks.db import TaskDB, iso
from market_lab.tasks.kinds import Kind, Outcome, transition
from market_lab.tasks.scheduler import Scheduler, latest_due_slot
from market_lab.tasks.schedule import parse_schedule

UTC = dt.timezone.utc


class FakeParams(BaseModel):
    value: int = 1


class Script:
    """What the fake kind returns next; tests push outcomes onto it."""

    def __init__(self):
        self.outcomes: list[Outcome] = []
        self.calls: list = []

    def run(self, params, ctx):
        self.calls.append((params, ctx))
        if not self.outcomes:
            return Outcome("succeeded", "ok", breached=False)
        nxt = self.outcomes.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


@pytest.fixture
def script(monkeypatch):
    s = Script()
    kind = Kind(name="fake", label="Fake", summary="", params_model=FakeParams, run=s.run,
                describe=lambda p: f"fake {p.value}",
                default_schedule={"type": "interval", "minutes": 60},
                dry_run_note="", raises_alerts=True)
    monkeypatch.setitem(kinds_mod.KINDS, "fake", kind)
    return s


@pytest.fixture
def db(tmp_path):
    return TaskDB(tmp_path / "tasks.db")


@pytest.fixture
def sched(db):
    return Scheduler(db, tick_seconds=0.01)


def make_ready(db, sched, **create):
    """Create, review, dry-run, and enable -- the full gate."""
    task = service.create_task(db, name="t", kind="fake", params={"value": 2}, **create)
    service.review(db, task["id"], checksum_seen=task["checksum"])
    service.queue_dry_run(db, task["id"])
    assert sched.work_one()
    return service.set_enabled(db, task["id"], True)


# ------------------------------------------------------------------ gates


def test_enable_refused_without_review_and_dry_run(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    with pytest.raises(service.ServiceError) as exc:
        service.set_enabled(db, task["id"], True)
    assert exc.value.status == 409

    service.review(db, task["id"], checksum_seen=task["checksum"])
    with pytest.raises(service.ServiceError):
        service.set_enabled(db, task["id"], True)       # reviewed, no dry run


def test_insufficient_dry_run_does_not_unlock_enable(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    service.review(db, task["id"], checksum_seen=task["checksum"])
    script.outcomes.append(Outcome("insufficient_data", "could not tell"))
    service.queue_dry_run(db, task["id"])
    sched.work_one()
    with pytest.raises(service.ServiceError):
        service.set_enabled(db, task["id"], True)


def test_full_gate_enables_and_schedules(db, sched, script):
    task = make_ready(db, sched)
    assert task["enabled"] and task["active_version"] == 1 and task["next_run_at"]
    assert script.calls[0][1].mode == "dry_run"


def test_review_bound_to_checksum(db, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    with pytest.raises(service.ServiceError) as exc:
        service.review(db, task["id"], checksum_seen="stale")
    assert exc.value.status == 409


def test_stale_save_is_409_and_edit_leaves_active_version_running(db, sched, script):
    task = make_ready(db, sched)
    saved = service.save_version(db, task["id"], expected_version=1, params={"value": 3},
                                 schedule={"type": "interval", "minutes": 60})
    assert saved["current_version"] == 2 and saved["active_version"] == 1 and saved["enabled"]
    assert saved["gates"] == {"reviewed": False, "dry_run": False, "active_is_current": False}
    with pytest.raises(service.ServiceError) as exc:
        service.save_version(db, task["id"], expected_version=1, params={}, schedule={"type": "interval", "minutes": 60})
    assert exc.value.status == 409


def test_invalid_params_are_422(db, script):
    with pytest.raises(service.ServiceError) as exc:
        service.create_task(db, name="t", kind="fake", params={"value": "not a number"})
    assert exc.value.status == 422


def test_one_dry_run_at_a_time(db, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    service.queue_dry_run(db, task["id"])
    with pytest.raises(service.ServiceError) as exc:
        service.queue_dry_run(db, task["id"])
    assert exc.value.status == 409


def test_checksum_ignores_key_order(db, script):
    a = service.create_task(db, name="a", kind="fake", params={"value": 1},
                            schedule={"minutes": 60, "type": "interval"})
    b = service.create_task(db, name="b", kind="fake", params={"value": 1},
                            schedule={"type": "interval", "minutes": 60})
    assert a["checksum"] == b["checksum"]


# ------------------------------------------------------------- scheduler


def _make_due(db, task_id, when):
    with db.transaction() as conn:
        conn.execute("UPDATE tasks SET next_run_at = ? WHERE id = ?", (iso(when), task_id))


def test_enqueue_is_idempotent_per_slot(db, sched, script):
    task = make_ready(db, sched)
    slot = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    _make_due(db, task["id"], slot)
    assert sched.enqueue_due(slot + dt.timedelta(minutes=1)) == 1
    _make_due(db, task["id"], slot)                    # same slot seen again
    assert sched.enqueue_due(slot + dt.timedelta(minutes=1)) == 0


def test_missed_slots_collapse_to_the_latest(db, sched, script):
    task = make_ready(db, sched)
    start = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    _make_due(db, task["id"], start)
    current = start + dt.timedelta(hours=5, minutes=10)   # down across five more slots
    assert sched.enqueue_due(current) == 1
    runs = [r for r in service.list_runs(db, task_id=task["id"]) if r["mode"] == "scheduled"]
    assert len(runs) == 1
    assert runs[0]["scheduled_for"] == iso(start + dt.timedelta(hours=5))
    assert service.get_task(db, task["id"])["next_run_at"] == iso(start + dt.timedelta(hours=6))


def test_latest_due_slot_keeps_grid():
    s = parse_schedule({"type": "interval", "minutes": 30})
    start = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    slot, following = latest_due_slot(s, start, start + dt.timedelta(minutes=95))
    assert slot == start + dt.timedelta(minutes=90)
    assert following == start + dt.timedelta(minutes=120)


def test_crash_recovery_marks_running_failed(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    run_id = service.queue_dry_run(db, task["id"])
    assert sched.claim() == run_id                     # claimed, then the process "dies"
    assert Scheduler(db).recover() == 1
    run = service.get_run(db, run_id)
    assert run["status"] == "failed" and "stopped before" in run["error"]


def test_claim_is_exclusive(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    service.queue_dry_run(db, task["id"])
    assert sched.claim() is not None
    assert sched.claim() is None


def test_kind_exception_becomes_failed_run(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    script.outcomes.append(RuntimeError("gateway down"))
    run_id = service.queue_dry_run(db, task["id"])
    sched.work_one()
    run = service.get_run(db, run_id)
    assert run["status"] == "failed" and "gateway down" in run["error"]


def test_lock_allows_one_scheduler(db):
    first, second = Scheduler(db, tick_seconds=0.01), Scheduler(db, tick_seconds=0.01)
    try:
        assert first.start()
        assert not second.start()
    finally:
        first.stop(timeout=5)
    assert second.start()
    second.stop(timeout=5)


# ---------------------------------------------------------------- alerts


def _scheduled_run(db, sched, task_id, slot):
    _make_due(db, task_id, slot)
    sched.enqueue_due(slot)
    return sched.work_one()


def test_alert_opens_and_needs_two_clean_runs_to_resolve(db, sched, script):
    task = make_ready(db, sched)
    t0 = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    script.outcomes += [
        Outcome("succeeded", "breached", breached=True),
        Outcome("insufficient_data", "no bars", breached=None),
        Outcome("succeeded", "fine", breached=False),
        Outcome("succeeded", "fine", breached=False),
    ]
    _scheduled_run(db, sched, task["id"], t0)
    assert service.get_task(db, task["id"])["open_alerts"] == 1
    assert service.get_task(db, task["id"])["last_state"] == "breach"

    _scheduled_run(db, sched, task["id"], t0 + dt.timedelta(hours=1))   # no decision: stays open
    assert service.get_task(db, task["id"])["open_alerts"] == 1

    _scheduled_run(db, sched, task["id"], t0 + dt.timedelta(hours=2))
    t = service.get_task(db, task["id"])
    assert t["open_alerts"] == 1 and t["last_state"] == "recovering"

    _scheduled_run(db, sched, task["id"], t0 + dt.timedelta(hours=3))
    t = service.get_task(db, task["id"])
    assert t["open_alerts"] == 0 and t["last_state"] == "healthy"
    assert service.list_alerts(db, state="resolved")


def test_dry_run_never_opens_an_alert(db, sched, script):
    task = service.create_task(db, name="t", kind="fake", params={})
    script.outcomes.append(Outcome("succeeded", "breached", breached=True))
    service.queue_dry_run(db, task["id"])
    sched.work_one()
    assert service.list_alerts(db) == []


def test_run_of_superseded_version_changes_nothing(db, sched, script):
    task = make_ready(db, sched)
    slot = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    _make_due(db, task["id"], slot)
    sched.enqueue_due(slot)
    service.set_enabled(db, task["id"], False)          # paused while the run was queued
    script.outcomes.append(Outcome("succeeded", "breached", breached=True))
    sched.work_one()
    assert service.list_alerts(db) == []


@pytest.mark.parametrize("alert_open,count,breached,expect", [
    (False, 0, None, (False, None, 0)),
    (True, 1, None, (True, None, 0)),          # no decision resets the streak
    (False, 0, True, (True, "opened", 0)),
    (True, 0, True, (True, None, 0)),
    (False, 0, False, (False, None, 0)),
    (True, 0, False, (True, None, 1)),
    (True, 1, False, (False, "resolved", 2)),
])
def test_transition(alert_open, count, breached, expect):
    t = transition(alert_open=alert_open, healthy_count=count, breached=breached)
    assert (t.open, t.action, t.healthy_count) == expect


def test_backups_written_on_definition_changes_only(db, sched, script):
    make_ready(db, sched)
    before = len(list(db.backup_dir.glob("tasks_*.db")))
    assert before >= 2                                  # create + enable
    slot = dt.datetime(2026, 10, 7, 1, 0, tzinfo=UTC)
    task_id = service.list_tasks(db)[0]["id"]
    _scheduled_run(db, sched, task_id, slot)
    assert len(list(db.backup_dir.glob("tasks_*.db"))) == before

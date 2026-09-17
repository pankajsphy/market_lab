"""The Backtesting tab's routes.

This is the first test of a job route in this repo -- the screener's
thread-and-poll pair, which this follows, has none.

Two behaviours carry it. The catalog must link each setup to its own
horizons, because that link exists nowhere else and the UI cannot filter
without it. And a setup must be *skipped* on a timeframe it never declared
rather than measured there, or the grid fills with cells that bury the ones
asked for.
"""

import time

import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import backtest_routes
from market_lab.dashboard_api.app import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def idle_job():
    """Every test starts from an idle job -- the module keeps one globally."""
    with backtest_routes._job_lock:
        backtest_routes._job.clear()
        backtest_routes._job.update({"status": "idle"})
    yield


def _wait(timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get("/api/backtest/job").json()
        if body["status"] in ("done", "failed"):
            return body
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def _body(**kw) -> dict:
    body = {
        "ticker": "TEST", "setups": ["channel_break"], "horizons": ["swing"],
        "exit_rule": "fixed", "stop_mode": "atr", "stop_value": 1.0,
        "target_mode": "atr", "target_value": 1.0, "cost_bps": 0.0,
    }
    body.update(kw)
    return body


# ------------------------------------------------------------------ catalog
def test_the_catalog_links_each_setup_to_its_own_horizons():
    """`/api/skills` ships the setup keys and the horizon table with no link
    between them, so a UI cannot tell which setups a timeframe supports. That
    link is why this endpoint exists.
    """
    body = client.get("/api/backtest/catalog").json()

    assert body["setups"]
    for setup in body["setups"]:
        assert setup["horizons"], f"{setup['key']} declares no horizons"
    channel = next(s for s in body["setups"] if s["key"] == "channel_break")
    assert channel["horizons"] == ["swing"]


def test_the_catalog_offers_every_stop_and_target_unit():
    body = client.get("/api/backtest/catalog").json()

    assert set(body["stop_modes"]) == {"atr", "percent"}
    assert set(body["target_modes"]) == {"atr", "percent", "rr"}


# ---------------------------------------------------------------- validation
def test_a_setup_is_skipped_on_a_timeframe_it_does_not_declare(monkeypatch):
    """`channel_break` is swing-only. Asked for on scalp as well, the grid must
    be one cell, not two.
    """
    monkeypatch.setattr(backtest_routes, "_run", lambda req, cells: None)

    body = client.post("/api/backtest/runs", json=_body(horizons=["swing", "scalp"])).json()

    assert body["total"] == 1


def test_a_selection_with_no_valid_combination_is_refused():
    """Better than starting a job that can only produce an empty table."""
    res = client.post("/api/backtest/runs", json=_body(horizons=["scalp"]))

    assert res.status_code == 400
    assert "declares" in res.json()["detail"]


def test_unknown_inputs_are_rejected_by_name():
    assert client.post("/api/backtest/runs", json=_body(setups=["nope"])).status_code == 400
    assert client.post("/api/backtest/runs", json=_body(horizons=["nope"])).status_code == 400
    assert client.post("/api/backtest/runs", json=_body(exit_rule="nope")).status_code == 400
    assert client.post("/api/backtest/runs", json=_body(stop_mode="nope")).status_code == 400
    assert client.post("/api/backtest/runs", json=_body(target_mode="nope")).status_code == 400
    assert client.post("/api/backtest/runs", json=_body(ticker="  ")).status_code == 400


def test_a_grid_larger_than_the_cap_is_refused():
    """A table of hundreds of rows is not something anyone reads."""
    monkeypatch_cells = [("swing", "channel_break")] * (backtest_routes._MAX_CELLS + 1)
    original = backtest_routes._cells
    backtest_routes._cells = lambda req: monkeypatch_cells
    try:
        res = client.post("/api/backtest/runs", json=_body())
    finally:
        backtest_routes._cells = original

    assert res.status_code == 400
    assert "cap" in res.json()["detail"]


# ----------------------------------------------------------------- the job
def test_a_second_run_while_one_is_going_is_a_conflict(monkeypatch):
    monkeypatch.setattr(backtest_routes, "_run", lambda req, cells: None)
    client.post("/api/backtest/runs", json=_body())

    assert client.post("/api/backtest/runs", json=_body()).status_code == 409


def test_the_job_reports_progress_against_a_total(monkeypatch):
    """A grid that shows nothing until it finishes is indistinguishable from a
    broken one, which is why this route has a counter the screener's lacks.
    """
    monkeypatch.setattr(backtest_routes, "_run", lambda req, cells: None)

    started = client.post("/api/backtest/runs", json=_body()).json()

    assert started["total"] == 1
    assert started["done"] == 0
    assert started["rows"] == []


def test_a_failing_worker_marks_the_job_failed_rather_than_killing_the_api():
    def _boom(req, cells):
        with backtest_routes._job_lock:
            backtest_routes._job["status"] = "failed"
            backtest_routes._job["error"] = "simulated"

    original = backtest_routes._run
    backtest_routes._run = _boom
    try:
        client.post("/api/backtest/runs", json=_body())
        body = _wait(timeout=10)
    finally:
        backtest_routes._run = original

    assert body["status"] == "failed"
    assert client.get("/api/backtest/catalog").status_code == 200


def test_the_job_starts_idle():
    assert client.get("/api/backtest/job").json()["status"] == "idle"

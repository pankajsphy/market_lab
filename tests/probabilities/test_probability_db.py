import pandas as pd
import pytest

from market_lab.probabilities.db import ProbabilityDB
from market_lab.probabilities.measure import SetupMeasurement


def _measurement(**overrides):
    base = dict(
        setup="unicorn", horizon="swing", variant="raw",
        levels=10, entered=8, no_entry=2, wins=5, losses=3, timeouts=0, session_closes=0,
        win_rate=0.625, win_rate_lb=0.31, avg_r=0.2, total_r=1.6, max_dd_r=-1.0,
        planned_rrr=1.0, bars=500, sessions=500, exit_rule="fixed",
        stop_atr_mult=1.0, target_atr_mult=1.0, note="",
    )
    return SetupMeasurement(**(base | overrides))


def _save(db, measurement, *, run_date="2026-08-30", ticker="AAPL"):
    db.save(run_date, ticker, "US", "library", "daily", 730, measurement, "2026-08-30T00:00:00Z")


@pytest.fixture
def db(tmp_path):
    return ProbabilityDB(tmp_path / "probabilities.db")


def test_saves_and_reads_back_a_row(db):
    _save(db, _measurement())

    rows = db.load_run("2026-08-30")

    assert len(rows) == 1
    assert rows.iloc[0]["setup"] == "unicorn"
    assert rows.iloc[0]["win_rate"] == pytest.approx(0.625)
    assert rows.iloc[0]["ticker"] == "AAPL"


def test_re_measuring_the_same_slice_updates_rather_than_duplicates(db):
    _save(db, _measurement(win_rate=0.625))
    _save(db, _measurement(win_rate=0.9, wins=9, entered=10))

    rows = db.load_run("2026-08-30")

    assert len(rows) == 1
    assert rows.iloc[0]["win_rate"] == pytest.approx(0.9)


def test_the_same_setup_on_two_horizons_is_two_rows_not_a_conflict(db):
    _save(db, _measurement(horizon="swing"))
    _save(db, _measurement(horizon="intraday"))

    assert len(db.load_run("2026-08-30")) == 2
    assert len(db.load_run("2026-08-30", horizon="intraday")) == 1


def test_raw_and_filtered_runs_coexist(db):
    _save(db, _measurement(variant="raw"))
    _save(db, _measurement(variant="pd_zone"))

    assert set(db.load_run("2026-08-30")["variant"]) == {"raw", "pd_zone"}


def test_different_exit_parameters_are_different_measurements(db):
    _save(db, _measurement(target_atr_mult=1.0))
    _save(db, _measurement(target_atr_mult=2.0))

    assert len(db.load_run("2026-08-30")) == 2


def test_load_run_defaults_to_the_most_recent(db):
    _save(db, _measurement(win_rate=0.5), run_date="2026-08-01")
    _save(db, _measurement(win_rate=0.8), run_date="2026-08-30")

    assert db.list_runs() == ["2026-08-30", "2026-08-01"]
    assert db.load_run().iloc[0]["win_rate"] == pytest.approx(0.8)


def test_latest_per_ticker_setup_reaches_across_runs(db):
    _save(db, _measurement(setup="unicorn", win_rate=0.5), run_date="2026-08-01")
    _save(db, _measurement(setup="unicorn", win_rate=0.8), run_date="2026-08-30")
    _save(db, _measurement(setup="rejection", win_rate=0.4), run_date="2026-08-01")

    latest = db.latest_per_ticker_setup(horizon="swing")

    assert set(latest["setup"]) == {"unicorn", "rejection"}
    assert latest[latest["setup"] == "unicorn"].iloc[0]["win_rate"] == pytest.approx(0.8)


def test_an_empty_database_reads_as_an_empty_frame(db):
    assert db.list_runs() == []
    assert db.load_run().empty

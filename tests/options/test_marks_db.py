"""The chain archive.

The properties that matter are the ones protecting data that cannot be
re-fetched: a day re-run must replace rather than double, and a stopped
archive must be visible rather than silently empty.
"""

import datetime as dt

import pandas as pd
import pytest

from market_lab.options.marks_db import OptionMarksDB, rows_from_chain


@pytest.fixture
def db(tmp_path):
    return OptionMarksDB(db_path=str(tmp_path / "marks.db"))


def _row(code="US.NFLX261002P69000", **over):
    row = {
        "code": code, "symbol": "NFLX", "expiry": "2026-10-02", "right": "P",
        "strike": 69.0, "bid": 0.36, "ask": 0.38, "last_price": 0.37,
        "iv": 31.778, "delta": -0.18, "underlying_spot": 72.16,
    }
    row.update(over)
    return row


def test_re_running_a_day_replaces_rather_than_doubles(db):
    """A refresh that failed halfway must be safe to repeat -- which is the
    only recovery available, since the day cannot be re-fetched later."""
    day = dt.date(2026, 9, 23)

    db.record([_row()], as_of=day)
    db.record([_row(last_price=0.41)], as_of=day)

    marks = db.marks_for("US.NFLX261002P69000")
    assert len(marks) == 1
    assert marks.iloc[0]["last_price"] == pytest.approx(0.41)


def test_the_same_contract_on_different_days_accumulates(db):
    """The whole point: one row per contract per day builds the series."""
    for i, day in enumerate([dt.date(2026, 9, 21), dt.date(2026, 9, 22), dt.date(2026, 9, 23)]):
        db.record([_row(last_price=0.30 + i * 0.05)], as_of=day)

    marks = db.marks_for("US.NFLX261002P69000")
    assert len(marks) == 3
    assert list(marks["as_of"]) == ["2026-09-21", "2026-09-22", "2026-09-23"]
    assert marks.iloc[-1]["last_price"] == pytest.approx(0.40)


def test_an_empty_archive_reports_itself_as_stale(db):
    """"Nothing recorded" and "recorded up to date" must not look alike."""
    status = db.status()

    assert status.rows == 0
    assert status.last_day is None
    assert status.stale is True


def test_a_gap_since_the_last_mark_is_reported(db):
    """A silent stop is this archive's worst failure -- nothing breaks and
    the loss is permanent by the time anyone notices."""
    db.record([_row()], as_of=dt.date(2026, 9, 1))

    status = db.status(today=dt.date(2026, 9, 23))

    assert status.days_since_last == 22
    assert status.stale is True


def test_a_current_archive_is_not_stale(db):
    db.record([_row()], as_of=dt.date(2026, 9, 23))

    assert db.status(today=dt.date(2026, 9, 23)).stale is False


def test_the_underlying_spot_is_kept_with_every_row(db):
    """Without it no Greek, implied vol or moneyness question in the archive
    can be checked or recomputed later."""
    db.record([_row()], as_of=dt.date(2026, 9, 23))

    assert db.marks_for("US.NFLX261002P69000").iloc[0]["underlying_spot"] == pytest.approx(72.16)


def test_a_chain_frame_translates_into_archive_rows():
    """Vendor field names are translated at the boundary so the archive's own
    schema stays readable a year from now."""
    frame = pd.DataFrame([{
        "code": "US.NFLX261002P69000", "bid_price": 0.36, "ask_price": 0.38,
        "last_price": 0.37, "option_implied_volatility": 31.778,
        "option_delta": -0.18, "option_open_interest": 658, "volume": 1034,
    }])

    rows = rows_from_chain(frame, symbol="nflx", spot=72.16)

    assert len(rows) == 1
    assert rows[0]["symbol"] == "NFLX"
    assert rows[0]["right"] == "P" and rows[0]["strike"] == pytest.approx(69.0)
    assert rows[0]["expiry"] == "2026-10-02"
    assert rows[0]["bid"] == pytest.approx(0.36)
    # Stored as the vendor reports it -- a percent. The decimal conversion
    # belongs at the model boundary, not in the archive.
    assert rows[0]["iv"] == pytest.approx(31.778)


def test_a_row_that_is_not_an_option_is_skipped_not_stored():
    frame = pd.DataFrame([{"code": "US.NFLX", "last_price": 72.16}])

    assert rows_from_chain(frame, symbol="NFLX", spot=72.16) == []


def test_writing_snapshots_the_archive(db, tmp_path):
    """Backed up on write, unlike the UI databases: the repo's test is
    whether the data is regenerable, and this is the least regenerable data
    in the project."""
    db.record([_row()], as_of=dt.date(2026, 9, 23))
    db.record([_row()], as_of=dt.date(2026, 9, 24))

    assert list((tmp_path / "backups").glob("option_marks_*.db"))

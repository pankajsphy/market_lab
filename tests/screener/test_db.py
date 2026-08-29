import pandas as pd
import pytest

from market_lab.screener.db import ScreenerDB


def _sample_df(scores, watchlist=False):
    return pd.DataFrame([
        {
            "ticker": f"T{i}", "market": "NASDAQ", "score": s, "trend_bias": "up",
            "trend_points": 30.0, "n_active_long_levels": 1, "confluence_points": 15.0,
            "profile_shape": "D", "value_area_position": "inside value area",
            "value_area_points": 20.0, "rsi": 55.0, "rsi_points": 10.0,
            "price": 100.0, "market_cap": 1e9, "sector": "Tech", "watchlist": watchlist,
        }
        for i, s in enumerate(scores)
    ])


@pytest.fixture
def db(tmp_path):
    return ScreenerDB(db_path=tmp_path / "screener.db")


def test_save_and_get_run_roundtrips(db):
    df = _sample_df([80.0, 60.0, 90.0])
    db.save_run("2026-08-15", df, created_at="2026-08-15T00:00:00+00:00")

    out = db.get_run("2026-08-15")

    assert len(out) == 3
    assert list(out["score"]) == [90.0, 80.0, 60.0]  # ranked descending


def test_save_run_is_idempotent_for_same_run_date(db):
    db.save_run("2026-08-15", _sample_df([50.0]), created_at="2026-08-15T00:00:00+00:00")
    db.save_run("2026-08-15", _sample_df([70.0, 71.0]), created_at="2026-08-15T01:00:00+00:00")

    out = db.get_run("2026-08-15")

    assert len(out) == 2  # replaced, not appended


def test_get_run_defaults_to_latest(db):
    db.save_run("2026-08-01", _sample_df([10.0]), created_at="2026-08-01T00:00:00+00:00")
    db.save_run("2026-08-08", _sample_df([20.0]), created_at="2026-08-08T00:00:00+00:00")

    out = db.get_run()

    assert out["run_date"].iloc[0] == "2026-08-08"


def test_list_run_dates_descending(db):
    db.save_run("2026-08-01", _sample_df([10.0]), created_at="2026-08-01T00:00:00+00:00")
    db.save_run("2026-08-15", _sample_df([10.0]), created_at="2026-08-15T00:00:00+00:00")
    db.save_run("2026-08-08", _sample_df([10.0]), created_at="2026-08-08T00:00:00+00:00")

    assert db.list_run_dates() == ["2026-08-15", "2026-08-08", "2026-08-01"]


def test_get_run_on_empty_db_returns_empty_dataframe(db):
    out = db.get_run()
    assert out.empty


def test_latest_run_date_none_when_empty(db):
    assert db.latest_run_date() is None


def test_save_and_get_run_roundtrips_watchlist_flag(db):
    df = pd.concat([_sample_df([10.0], watchlist=True), _sample_df([90.0], watchlist=False)], ignore_index=True)
    df.loc[0, "ticker"] = "PINNED.AX"
    df.loc[1, "ticker"] = "TOPSCORER"
    db.save_run("2026-08-15", df, created_at="2026-08-15T00:00:00+00:00")

    out = db.get_run("2026-08-15")

    assert bool(out.loc[out["ticker"] == "PINNED.AX", "watchlist"].iloc[0]) is True
    assert bool(out.loc[out["ticker"] == "TOPSCORER", "watchlist"].iloc[0]) is False

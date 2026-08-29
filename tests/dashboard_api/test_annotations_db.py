import pytest

from market_lab.dashboard_api.annotations_db import AnnotationsDB


@pytest.fixture
def db(tmp_path):
    return AnnotationsDB(db_path=str(tmp_path / "chart_annotations.db"))


def test_get_returns_none_when_nothing_saved(db):
    assert db.get("AAPL", "daily") is None


def test_upsert_then_get_round_trip(db):
    shapes = [{"type": "line", "x0": 1, "y0": 1, "x1": 2, "y1": 2}]
    annotations = [{"x": 1, "y": 1, "text": "Note"}]
    db.upsert("aapl", "daily", shapes, annotations)

    saved = db.get("AAPL", "daily")
    assert saved == {"shapes": shapes, "annotations": annotations}


def test_upsert_overwrites_existing_row(db):
    db.upsert("AAPL", "daily", [{"a": 1}], [])
    db.upsert("AAPL", "daily", [{"a": 2}], [{"x": 1}])

    saved = db.get("AAPL", "daily")
    assert saved == {"shapes": [{"a": 2}], "annotations": [{"x": 1}]}


def test_different_ktypes_are_independent(db):
    db.upsert("AAPL", "daily", [{"a": 1}], [])
    db.upsert("AAPL", "15min", [{"a": 2}], [])

    assert db.get("AAPL", "daily") == {"shapes": [{"a": 1}], "annotations": []}
    assert db.get("AAPL", "15min") == {"shapes": [{"a": 2}], "annotations": []}


def test_different_symbols_are_independent(db):
    db.upsert("AAPL", "daily", [{"a": 1}], [])
    db.upsert("MSFT", "daily", [{"a": 2}], [])

    assert db.get("AAPL", "daily") == {"shapes": [{"a": 1}], "annotations": []}
    assert db.get("MSFT", "daily") == {"shapes": [{"a": 2}], "annotations": []}


def test_clear_removes_saved_row(db):
    db.upsert("AAPL", "daily", [{"a": 1}], [])
    db.clear("AAPL", "daily")
    assert db.get("AAPL", "daily") is None


def test_clear_is_idempotent_when_nothing_saved(db):
    db.clear("AAPL", "daily")  # should not raise
    assert db.get("AAPL", "daily") is None


def test_symbol_is_normalized(db):
    db.upsert("aapl", "daily", [{"a": 1}], [])
    assert db.get("AAPL", "daily") == {"shapes": [{"a": 1}], "annotations": []}

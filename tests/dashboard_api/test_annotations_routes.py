import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import annotations_routes
from market_lab.dashboard_api.annotations_db import AnnotationsDB
from market_lab.dashboard_api.app import app


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    db = AnnotationsDB(db_path=str(tmp_path / "chart_annotations.db"))
    monkeypatch.setattr(annotations_routes, "_db", db)
    return db


@pytest.fixture
def client():
    return TestClient(app)


def test_get_empty_when_nothing_saved(client):
    resp = client.get("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert resp.status_code == 200
    assert resp.json() == {"shapes": [], "annotations": []}


def test_put_then_get_round_trip(client):
    body = {
        "shapes": [{"type": "line", "x0": 1, "y0": 1, "x1": 2, "y1": 2}],
        "annotations": [{"x": 1, "y": 1, "text": "Note"}],
    }
    put_resp = client.put("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"}, json=body)
    assert put_resp.status_code == 200
    assert put_resp.json() == {"ok": True}

    get_resp = client.get("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert get_resp.json() == body


def test_put_overwrites_previous_save(client):
    client.put("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"}, json={"shapes": [{"a": 1}], "annotations": []})
    client.put("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"}, json={"shapes": [{"a": 2}], "annotations": []})

    resp = client.get("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert resp.json()["shapes"] == [{"a": 2}]


def test_different_ktype_is_independent(client):
    client.put("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"}, json={"shapes": [{"a": 1}], "annotations": []})

    resp = client.get("/api/annotations", params={"symbol": "AAPL", "ktype": "15min"})
    assert resp.json() == {"shapes": [], "annotations": []}


def test_delete_clears_saved_annotations(client):
    client.put("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"}, json={"shapes": [{"a": 1}], "annotations": []})

    delete_resp = client.delete("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert delete_resp.status_code == 200
    assert delete_resp.json() == {"ok": True}

    get_resp = client.get("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert get_resp.json() == {"shapes": [], "annotations": []}


def test_delete_is_idempotent(client):
    resp = client.delete("/api/annotations", params={"symbol": "AAPL", "ktype": "daily"})
    assert resp.status_code == 200


def test_get_requires_symbol_and_ktype(client):
    resp = client.get("/api/annotations", params={"symbol": "AAPL"})
    assert resp.status_code == 422

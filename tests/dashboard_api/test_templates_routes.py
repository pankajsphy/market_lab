"""Routes for chart templates."""

import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import templates_routes
from market_lab.dashboard_api.app import app
from market_lab.dashboard_api.templates_db import TemplatesDB

client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(templates_routes, "_db", TemplatesDB(db_path=str(tmp_path / "t.db")))


def _body(**kw):
    body = {"id": "tpl-1", "name": "Swing study", "ktype": "daily",
            "indicator_ktype": "", "lookback_days": 380,
            "indicators": ["structure", "ema10"]}
    body.update(kw)
    return body


def test_a_template_can_be_saved_and_listed():
    client.post("/api/templates", json=_body())

    listed = client.get("/api/templates").json()

    assert [t["name"] for t in listed] == ["Swing study"]
    assert listed[0]["indicators"] == ["structure", "ema10"]


def test_an_id_the_catalog_no_longer_knows_is_reported_not_removed():
    """A template outlives the catalog it was saved against. The renderer
    already drops unknown ids silently, so the count is surfaced instead of
    the template failing to load -- or being quietly edited.
    """
    body = client.post(
        "/api/templates", json=_body(indicators=["structure", "retired_overlay"])
    ).json()

    assert body["unknown_ids"] == ["retired_overlay"]
    assert "retired_overlay" in body["indicators"]


def test_a_duplicate_name_is_a_conflict_not_a_server_error():
    """409 so the UI can offer to overwrite rather than reporting a fault."""
    client.post("/api/templates", json=_body())

    res = client.post("/api/templates", json=_body(id="tpl-2"))

    assert res.status_code == 409


def test_a_blank_name_is_rejected_by_validation():
    assert client.post("/api/templates", json=_body(name="")).status_code == 422


def test_a_template_can_be_renamed_and_overwritten():
    client.post("/api/templates", json=_body())

    renamed = client.patch("/api/templates/tpl-1", json={"name": "Renamed"}).json()
    assert renamed["name"] == "Renamed"

    rebuilt = client.patch("/api/templates/tpl-1", json={"indicators": ["volume"]}).json()
    assert rebuilt["indicators"] == ["volume"]


def test_an_empty_patch_is_rejected():
    client.post("/api/templates", json=_body())

    assert client.patch("/api/templates/tpl-1", json={}).status_code == 400


def test_curating_a_missing_template_is_a_404():
    assert client.patch("/api/templates/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/templates/nope").status_code == 404


def test_a_template_can_be_deleted():
    client.post("/api/templates", json=_body())

    assert client.delete("/api/templates/tpl-1").status_code == 200
    assert client.get("/api/templates").json() == []

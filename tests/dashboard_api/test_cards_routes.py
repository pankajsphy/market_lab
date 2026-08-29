import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import cards_routes
from market_lab.dashboard_api.app import app
from market_lab.dashboard_api.cards_db import CardsDB


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    db = CardsDB(db_path=str(tmp_path / "chart_cards.db"))
    monkeypatch.setattr(cards_routes, "_db", db)
    return db


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def tab_id(client):
    return client.get("/api/tabs").json()[0]["id"]


def test_first_visit_seeds_a_tab(client):
    # Otherwise a fresh install lands on an empty dashboard with nothing to
    # click and no way to make a card.
    tabs = client.get("/api/tabs").json()
    assert len(tabs) == 1
    assert tabs[0]["name"] == "Charts"


def test_seeding_happens_only_once(client):
    client.get("/api/tabs")
    assert len(client.get("/api/tabs").json()) == 1


def test_tab_crud_roundtrip(client, tab_id):
    resp = client.post("/api/tabs", json={"id": "t2", "name": "Crypto", "symbol": "btc-usd"})
    assert resp.status_code == 200
    assert resp.json()["symbol"] == "BTC-USD"

    assert client.put("/api/tabs/t2", json={"name": "Crypto intraday"}).status_code == 200
    names = {t["id"]: t["name"] for t in client.get("/api/tabs").json()}
    assert names["t2"] == "Crypto intraday"

    assert client.delete("/api/tabs/t2").status_code == 200
    assert [t["id"] for t in client.get("/api/tabs").json()] == [tab_id]


def test_card_crud_roundtrip(client, tab_id):
    resp = client.post("/api/cards", json={"id": "c1", "tab_id": tab_id, "ktype": "15min"})
    assert resp.status_code == 200

    cards = client.get(f"/api/tabs/{tab_id}/cards").json()
    assert [c["id"] for c in cards] == ["c1"]
    assert cards[0]["ktype"] == "15min"

    assert client.put("/api/cards/c1", json={"indicators": ["rsi", "macd"]}).status_code == 200
    assert client.get(f"/api/tabs/{tab_id}/cards").json()[0]["indicators"] == ["rsi", "macd"]

    assert client.delete("/api/cards/c1").status_code == 200
    assert client.get(f"/api/tabs/{tab_id}/cards").json() == []


def test_a_card_follows_its_tab_until_pinned(client, tab_id):
    client.post("/api/cards", json={"id": "c1", "tab_id": tab_id})
    assert client.get(f"/api/tabs/{tab_id}/cards").json()[0]["symbol"] is None

    client.put("/api/cards/c1", json={"symbol": "ltr.ax"})
    assert client.get(f"/api/tabs/{tab_id}/cards").json()[0]["symbol"] == "LTR.AX"

    # An explicit empty string releases it back to the tab's symbol.
    client.put("/api/cards/c1", json={"symbol": ""})
    assert client.get(f"/api/tabs/{tab_id}/cards").json()[0]["symbol"] is None


def test_omitting_a_field_leaves_it_alone(client, tab_id):
    # `exclude_unset` is what separates "clear the symbol" from "don't
    # touch the symbol" -- both arrive as a null-ish value otherwise.
    client.post("/api/cards", json={"id": "c1", "tab_id": tab_id, "symbol": "BHP.AX"})

    client.put("/api/cards/c1", json={"lookback_days": 30})

    card = client.get(f"/api/tabs/{tab_id}/cards").json()[0]
    assert card["symbol"] == "BHP.AX"
    assert card["lookback_days"] == 30


def test_deleting_a_tab_takes_its_cards_only(client, tab_id):
    client.post("/api/tabs", json={"id": "t2", "name": "Other"})
    client.post("/api/cards", json={"id": "c1", "tab_id": tab_id})
    client.post("/api/cards", json={"id": "c2", "tab_id": "t2"})

    client.delete(f"/api/tabs/{tab_id}")

    assert client.get(f"/api/tabs/{tab_id}/cards").json() == []
    assert [c["id"] for c in client.get("/api/tabs/t2/cards").json()] == ["c2"]


def test_reorder_endpoints_are_not_shadowed_by_the_id_routes(client, tab_id):
    # `/tabs/order` must register before `/tabs/{tab_id}`, or "order" gets
    # captured as an id and reordering silently 404s.
    client.post("/api/tabs", json={"id": "t2", "name": "Two"})
    assert client.put("/api/tabs/order", json={"ids": ["t2", tab_id]}).status_code == 200
    assert [t["id"] for t in client.get("/api/tabs").json()] == ["t2", tab_id]

    for cid in ("c1", "c2"):
        client.post("/api/cards", json={"id": cid, "tab_id": tab_id})
    assert client.put("/api/cards/order", json={"ids": ["c2", "c1"]}).status_code == 200
    assert [c["id"] for c in client.get(f"/api/tabs/{tab_id}/cards").json()] == ["c2", "c1"]


def test_unknown_ids_404(client):
    assert client.put("/api/tabs/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/tabs/nope").status_code == 404
    assert client.put("/api/cards/nope", json={"ktype": "1h"}).status_code == 404
    assert client.delete("/api/cards/nope").status_code == 404


def test_cards_for_an_unknown_tab_is_empty_not_an_error(client):
    assert client.get("/api/tabs/nope/cards").json() == []

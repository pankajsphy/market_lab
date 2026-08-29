import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import portfolio_routes
from market_lab.dashboard_api.app import app
from market_lab.portfolio.db import PortfolioDB


@pytest.fixture(autouse=True)
def _tmp_db(tmp_path, monkeypatch):
    db = PortfolioDB(db_path=str(tmp_path / "portfolio.db"))
    monkeypatch.setattr(portfolio_routes, "_db", db)
    return db


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(portfolio_routes.service, "fetch_last_and_prev_close", lambda tickers: {})
    monkeypatch.setattr(portfolio_routes.service, "fetch_price_history", lambda tickers, start, end: {})


@pytest.fixture
def client():
    return TestClient(app)


def test_holdings_empty(client):
    resp = client.get("/api/portfolio/holdings")
    assert resp.status_code == 200
    assert resp.json() == []


def test_summary_empty(client):
    resp = client.get("/api/portfolio/summary")
    assert resp.status_code == 200
    body = resp.json()
    assert body["market_value"] == 0
    assert body["cash"] == 0.0


def test_performance_returns_plotly_figure(client):
    resp = client.get("/api/portfolio/performance", params={"range": "1M"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/json"
    assert "data" in resp.json()


def test_performance_rejects_unknown_range(client):
    resp = client.get("/api/portfolio/performance", params={"range": "bogus"})
    assert resp.status_code == 400


def test_transaction_full_crud_roundtrip(client):
    post_resp = client.post(
        "/api/portfolio/transactions",
        json={"ticker": "aapl", "side": "BUY", "trade_date": "2026-01-01", "shares": 10, "price": 100.0},
    )
    assert post_resp.status_code == 200
    trade_id = post_resp.json()["id"]

    get_resp = client.get("/api/portfolio/transactions")
    assert get_resp.status_code == 200
    rows = get_resp.json()
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAPL"
    assert rows[0]["id"] == trade_id

    put_resp = client.put(f"/api/portfolio/transactions/{trade_id}", json={"price": 105.0})
    assert put_resp.status_code == 200
    assert client.get("/api/portfolio/transactions").json()[0]["price"] == 105.0

    delete_resp = client.delete(f"/api/portfolio/transactions/{trade_id}")
    assert delete_resp.status_code == 200
    assert client.get("/api/portfolio/transactions").json() == []


def test_transaction_oversell_returns_400(client):
    resp = client.post(
        "/api/portfolio/transactions",
        json={"ticker": "AAPL", "side": "SELL", "trade_date": "2026-01-01", "shares": 10, "price": 100.0},
    )
    assert resp.status_code == 400


def test_transaction_delete_unknown_id_returns_404(client):
    resp = client.delete("/api/portfolio/transactions/999")
    assert resp.status_code == 404


def test_transaction_update_that_would_oversell_returns_400(client):
    id1 = client.post(
        "/api/portfolio/transactions",
        json={"ticker": "AAPL", "side": "BUY", "trade_date": "2026-01-01", "shares": 10, "price": 100.0},
    ).json()["id"]
    client.post(
        "/api/portfolio/transactions",
        json={"ticker": "AAPL", "side": "SELL", "trade_date": "2026-02-01", "shares": 10, "price": 150.0},
    )

    resp = client.put(f"/api/portfolio/transactions/{id1}", json={"shares": 5})
    assert resp.status_code == 400


def test_dividend_full_crud_roundtrip(client):
    post_resp = client.post(
        "/api/portfolio/dividends", json={"ticker": "aapl", "pay_date": "2026-01-15", "amount": 12.5}
    )
    assert post_resp.status_code == 200
    dividend_id = post_resp.json()["id"]

    assert len(client.get("/api/portfolio/dividends").json()) == 1

    put_resp = client.put(f"/api/portfolio/dividends/{dividend_id}", json={"amount": 20.0})
    assert put_resp.status_code == 200
    assert client.get("/api/portfolio/dividends").json()[0]["amount"] == 20.0

    delete_resp = client.delete(f"/api/portfolio/dividends/{dividend_id}")
    assert delete_resp.status_code == 200
    assert client.get("/api/portfolio/dividends").json() == []


def test_dividend_delete_unknown_id_returns_404(client):
    resp = client.delete("/api/portfolio/dividends/999")
    assert resp.status_code == 404


def test_cash_full_crud_roundtrip(client):
    post_resp = client.post(
        "/api/portfolio/cash", json={"type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 1000.0}
    )
    assert post_resp.status_code == 200
    cash_id = post_resp.json()["id"]

    summary = client.get("/api/portfolio/summary").json()
    assert summary["cash"] == 1000.0

    put_resp = client.put(f"/api/portfolio/cash/{cash_id}", json={"amount": 2000.0})
    assert put_resp.status_code == 200
    assert client.get("/api/portfolio/summary").json()["cash"] == 2000.0

    delete_resp = client.delete(f"/api/portfolio/cash/{cash_id}")
    assert delete_resp.status_code == 200
    assert client.get("/api/portfolio/summary").json()["cash"] == 0.0


def test_cash_post_bad_type_returns_400(client):
    resp = client.post("/api/portfolio/cash", json={"type": "BOGUS", "txn_date": "2026-01-01", "amount": 1.0})
    assert resp.status_code == 400


def test_cash_owners_endpoint_lists_the_accepted_owners(client):
    resp = client.get("/api/portfolio/cash/owners")
    assert resp.status_code == 200
    assert resp.json() == ["Pankaj", "Shivani"]


def test_cash_roundtrips_its_owner(client):
    resp = client.post(
        "/api/portfolio/cash",
        json={"owner": "Shivani", "type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 1000.0},
    )
    assert resp.status_code == 200

    entries = client.get("/api/portfolio/cash").json()
    assert [e["owner"] for e in entries] == ["Shivani"]


def test_cash_without_an_owner_falls_back_to_the_primary(client):
    # Keeps older clients (and any scripted POST) working unchanged.
    client.post("/api/portfolio/cash", json={"type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 10.0})
    assert client.get("/api/portfolio/cash").json()[0]["owner"] == "Pankaj"


def test_cash_post_unknown_owner_returns_400(client):
    resp = client.post(
        "/api/portfolio/cash",
        json={"owner": "Nobody", "type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 1.0},
    )
    assert resp.status_code == 400


def test_cash_owner_can_be_reassigned_via_put(client):
    cash_id = client.post(
        "/api/portfolio/cash", json={"type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 100.0}
    ).json()["id"]

    assert client.put(f"/api/portfolio/cash/{cash_id}", json={"owner": "Shivani"}).status_code == 200
    assert client.get("/api/portfolio/cash").json()[0]["owner"] == "Shivani"


def test_summary_cash_stays_the_household_total(client):
    # The summary tile is deliberately combined -- splitting is a panel-level
    # concern, not a portfolio-level one.
    client.post(
        "/api/portfolio/cash",
        json={"owner": "Pankaj", "type": "DEPOSIT", "txn_date": "2026-01-01", "amount": 100.0},
    )
    client.post(
        "/api/portfolio/cash",
        json={"owner": "Shivani", "type": "DEPOSIT", "txn_date": "2026-01-02", "amount": 250.0},
    )

    assert client.get("/api/portfolio/summary").json()["cash"] == 350.0

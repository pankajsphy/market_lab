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
    # Nothing held and no cash means no currency has anything to report,
    # so there are no blocks -- rather than a zero in a currency that was
    # never chosen.
    assert resp.json() == {"by_currency": []}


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
    # Cash with no currency recorded is AUD -- see the db migration.
    aud = next(b for b in summary["by_currency"] if b["currency"] == "AUD")
    assert aud["cash"] == 1000.0

    put_resp = client.put(f"/api/portfolio/cash/{cash_id}", json={"amount": 2000.0})
    assert put_resp.status_code == 200
    def _aud_cash() -> float:
        # Absent once the last row is deleted: a currency with nothing in it
        # gets no block at all, which reads the same as a zero balance.
        blocks = client.get("/api/portfolio/summary").json()["by_currency"]
        return next((b["cash"] for b in blocks if b["currency"] == "AUD"), 0.0)

    assert _aud_cash() == 2000.0

    delete_resp = client.delete(f"/api/portfolio/cash/{cash_id}")
    assert delete_resp.status_code == 200
    assert _aud_cash() == 0.0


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

    blocks = client.get("/api/portfolio/summary").json()["by_currency"]
    aud = next(b for b in blocks if b["currency"] == "AUD")
    assert aud["cash"] == 350.0


# ---------------------------------------------------------------------------
# Reconciliation -- ledger against the broker
# ---------------------------------------------------------------------------


def _deal(code, date, side, qty, price):
    return {"code": code, "create_time": f"{date} 10:00:00", "trd_side": side,
            "qty": qty, "price": price}


def test_reconcile_aggregates_partial_fills_before_comparing(client, monkeypatch):
    """The broker records every partial fill -- one real KCN sell came back
    as 202, 193 and 5 on the same day -- while the ledger holds one line per
    order. Comparing row to row would score that perfectly-reconciling trade
    as four discrepancies.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="KCN.AX", side="SELL", trade_date="2026-08-20", shares=400, price=2.0,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [
                _deal("AU.KCN", "2026-08-20", "SELL", 202, 2.0),
                _deal("AU.KCN", "2026-08-20", "SELL", 193, 2.0),
                _deal("AU.KCN", "2026-08-20", "SELL", 5, 2.0),
            ],
            "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": "2026-08-20", "end": "2026-08-20"},
            "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-08-01", "end": "2026-08-31"}
    ).json()

    assert body["counts"] == {
        "agreed": 1, "differing": 0, "ledger_only": 0, "broker_only": 0, "other_broker": 0,
    }
    assert body["agreed"][0]["broker_fills"] == 3
    assert body["agreed"][0]["broker_shares"] == 400.0


def test_reconcile_translates_the_brokers_symbols(client, monkeypatch):
    """OpenD says `AU.KCN` and `US.AAPL`; the ledger says `KCN.AX` and
    `AAPL`. Without the translation every row is a false discrepancy.
    """
    from market_lab.dashboard_api import portfolio_routes

    assert portfolio_routes._broker_symbol("AU.KCN") == "KCN.AX"
    assert portfolio_routes._broker_symbol("US.AAPL") == "AAPL"


def test_reconcile_only_compares_the_named_owners_trades(client, monkeypatch):
    """OpenD logs in as one person. Comparing the household ledger against it
    would report the other person's entire history as missing.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="CBA.AX", side="BUY", trade_date="2026-08-20", shares=5, price=100.0,
        owner="Shivani",
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [], "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": None, "end": None}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile",
        params={"owner": "Pankaj", "start": "2026-08-01", "end": "2026-08-31"},
    ).json()

    assert body["counts"]["ledger_only"] == 0


def test_trades_from_another_broker_are_set_aside_not_flagged(client, monkeypatch):
    """OpenD only sees moomoo. A CMC trade can never match a moomoo fill, so
    counting it as a discrepancy would leave a permanent block of false
    "missing" rows obscuring the real ones.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="CBA.AX", side="BUY", trade_date="2026-08-20", shares=10, price=100.0,
        broker="cmc",
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [], "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": None, "end": None}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-08-01", "end": "2026-08-31"}
    ).json()

    assert body["counts"]["ledger_only"] == 0
    assert body["counts"]["other_broker"] == 1
    assert body["other_broker"][0]["broker"] == "cmc"


def test_an_unrecorded_broker_is_still_reconciled(client, monkeypatch):
    """Blank means "not recorded", not "elsewhere". Excluding blanks would
    silently drop most of the ledger out of the report.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="CBA.AX", side="BUY", trade_date="2026-08-20", shares=10, price=100.0,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [], "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": None, "end": None}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-08-01", "end": "2026-08-31"}
    ).json()

    assert body["counts"]["ledger_only"] == 1
    assert body["counts"]["other_broker"] == 0


# ---------------------------------------------------------------------------
# Importing broker fills into the ledger
# ---------------------------------------------------------------------------


def test_import_writes_the_chosen_rows(client):
    body = {
        "owner": "Shivani",
        "rows": [
            {"ticker": "BRE.AX", "trade_date": "2026-09-04", "side": "BUY",
             "shares": 600, "price": 3.50},
            {"ticker": "BRE.AX", "trade_date": "2026-09-08", "side": "SELL",
             "shares": 600, "price": 3.88},
        ],
    }

    result = client.post("/api/portfolio/import", json=body).json()

    assert result["imported"] == 2
    rows = client.get("/api/portfolio/transactions", params={"owner": "Shivani"}).json()
    assert {r["side"] for r in rows} == {"BUY", "SELL"}
    assert all(r["broker"] == "moomoo" for r in rows)


def test_a_buy_and_the_sell_it_funds_import_together(client):
    """The reason the batch is validated once rather than row by row: every
    intermediate state is inconsistent by construction, so validating each in
    turn would reject work that is correct as a whole.
    """
    body = {
        "owner": "Shivani",
        "rows": [
            {"ticker": "BRE.AX", "trade_date": "2026-09-04", "side": "BUY",
             "shares": 600, "price": 3.50},
            {"ticker": "BRE.AX", "trade_date": "2026-09-08", "side": "SELL",
             "shares": 600, "price": 3.88},
        ],
    }

    assert client.post("/api/portfolio/import", json=body).status_code == 200


def test_a_rejected_import_writes_nothing(client):
    """All or nothing. A partially applied import is worse than a refused one
    -- it leaves a ledger nobody has checked.
    """
    before = len(client.get("/api/portfolio/transactions").json())
    body = {
        "owner": "Shivani",
        "rows": [
            {"ticker": "BRE.AX", "trade_date": "2026-09-04", "side": "BUY",
             "shares": 600, "price": 3.50},
            # Sells more than was ever bought.
            {"ticker": "BRE.AX", "trade_date": "2026-09-08", "side": "SELL",
             "shares": 9999, "price": 3.88},
        ],
    }

    response = client.post("/api/portfolio/import", json=body)

    assert response.status_code == 400
    assert "nothing written" in response.json()["detail"]
    assert len(client.get("/api/portfolio/transactions").json()) == before


def test_one_owners_import_cannot_be_funded_by_the_others_shares(client):
    client.post("/api/portfolio/import", json={
        "owner": "Pankaj",
        "rows": [{"ticker": "BRE.AX", "trade_date": "2026-09-04", "side": "BUY",
                  "shares": 600, "price": 3.50}],
    })

    response = client.post("/api/portfolio/import", json={
        "owner": "Shivani",
        "rows": [{"ticker": "BRE.AX", "trade_date": "2026-09-08", "side": "SELL",
                  "shares": 600, "price": 3.88}],
    })

    assert response.status_code == 400


def test_an_unknown_owner_is_refused(client):
    response = client.post("/api/portfolio/import", json={
        "owner": "Nobody",
        "rows": [{"ticker": "BRE.AX", "trade_date": "2026-09-04", "side": "BUY",
                  "shares": 1, "price": 1.0}],
    })

    assert response.status_code == 400


def test_an_empty_import_is_a_no_op(client):
    result = client.post("/api/portfolio/import", json={"owner": "Shivani", "rows": []}).json()

    assert result == {"imported": 0, "ids": []}


def test_a_near_duplicate_fill_is_flagged_not_hidden(client, monkeypatch):
    """This ledger date-shifts and consolidates -- one ACDC buy sits on 07-07
    against the broker's 07-06. Importing such a row would double the
    position, which is the one way this feature can do real damage. Flagged
    rather than filtered: the match is a guess, and a row the guess is wrong
    about must still be importable.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="ACDC.AX", side="BUY", trade_date="2026-07-07", shares=9, price=142.25,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [_deal("AU.ACDC", "2026-07-06", "BUY", 9, 142.25)],
            "requested": {"start": "2026-07-01", "end": "2026-07-31"},
            "returned": {"start": "2026-07-06", "end": "2026-07-06"}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-07-01", "end": "2026-07-31"}
    ).json()

    assert body["counts"]["broker_only"] == 1
    assert body["broker_only"][0]["possible_duplicate_of"] == "2026-07-07"


def test_a_genuinely_missing_fill_is_not_flagged(client, monkeypatch):
    from market_lab.dashboard_api import moomoo_routes

    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [_deal("AU.BRE", "2026-09-08", "SELL", 600, 3.88)],
            "requested": {"start": "2026-09-01", "end": "2026-09-30"},
            "returned": {"start": "2026-09-08", "end": "2026-09-08"}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-09-01", "end": "2026-09-30"}
    ).json()

    assert body["broker_only"][0]["possible_duplicate_of"] is None


def test_a_sell_the_ledger_cannot_cover_is_flagged_before_import(client, monkeypatch):
    """Brokers hand out promotional shares -- a position with no purchase
    behind it. Importing the eventual sale alone strands it and the batch is
    refused, so the user meets a raw oversell error instead of the
    explanation. Flagged up front, with the shortfall named.
    """
    from market_lab.dashboard_api import moomoo_routes

    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [_deal("US.NVDA", "2026-07-22", "SELL", 1.0, 210.80)],
            "requested": {"start": "2026-07-01", "end": "2026-07-31"},
            "returned": {"start": "2026-07-22", "end": "2026-07-22"}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-07-01", "end": "2026-07-31"}
    ).json()

    assert body["broker_only"][0]["uncovered_shares"] == 1.0


def test_a_sell_the_ledger_can_cover_is_not_flagged(client, monkeypatch):
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="NVDA", side="BUY", trade_date="2026-01-01", shares=1.3, price=0.0,
        note="promotional grant",
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [_deal("US.NVDA", "2026-07-22", "SELL", 1.0, 210.80)],
            "requested": {"start": "2026-07-01", "end": "2026-07-31"},
            "returned": {"start": "2026-07-22", "end": "2026-07-22"}, "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-07-01", "end": "2026-07-31"}
    ).json()

    assert body["broker_only"][0]["uncovered_shares"] is None


# ------------------------------------------------- partly-imported trading day
def test_a_partly_imported_day_offers_the_remainder(client, monkeypatch):
    """The real failure this came from: Shivani's 4DX.AX sat 635 shares
    short of the broker for a day.

    An import run mid-session captures the fills that exist at that moment.
    Anything filled afterwards lands on a date the ledger already has a row
    for, so it is `differing`, not `broker_only` -- and `differing` was only
    ever *counted* on screen, never importable. The position stayed wrong
    with the discrepancy in plain sight.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    # Imported at 12:37, when only the first order had filled.
    portfolio_routes._db.insert_trade(
        ticker="4DX.AX", side="BUY", trade_date="2026-09-21", shares=500, price=4.11,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [
                _deal("AU.4DX", "2026-09-21", "BUY", 500, 4.11),
                # A second order, filled at 15:54 in four partials.
                _deal("AU.4DX", "2026-09-21", "BUY", 21, 4.11),
                _deal("AU.4DX", "2026-09-21", "BUY", 1, 4.11),
                _deal("AU.4DX", "2026-09-21", "BUY", 262, 4.11),
                _deal("AU.4DX", "2026-09-21", "BUY", 351, 4.11),
            ],
            "requested": {"start": "2026-09-01", "end": "2026-09-30"},
            "returned": {"start": "2026-09-21", "end": "2026-09-21"},
            "note": None,
        },
    )

    body = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-09-01", "end": "2026-09-30"}
    ).json()

    assert body["counts"]["differing"] == 1
    entry = body["differing"][0]
    assert entry["ledger_shares"] == 500.0
    assert entry["broker_shares"] == 1135.0
    assert entry["remainder_shares"] == 635.0
    assert entry["remainder_price"] == pytest.approx(4.11)


def test_the_remainder_is_priced_by_what_is_left_not_the_days_vwap(client, monkeypatch):
    """Two orders at different prices: importing the remainder must leave
    the day's total consideration equal to what the broker actually charged.
    Pricing it at the day's VWAP would quietly misstate the cost basis.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="KCN.AX", side="BUY", trade_date="2026-08-20", shares=100, price=2.00,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [
                _deal("AU.KCN", "2026-08-20", "BUY", 100, 2.00),
                _deal("AU.KCN", "2026-08-20", "BUY", 300, 3.00),
            ],
            "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": "2026-08-20", "end": "2026-08-20"},
            "note": None,
        },
    )

    entry = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-08-01", "end": "2026-08-31"}
    ).json()["differing"][0]

    assert entry["remainder_shares"] == 300.0
    # The day's VWAP is 2.75; the part actually missing was bought at 3.00.
    assert entry["remainder_price"] == pytest.approx(3.00)
    total = 100 * 2.00 + entry["remainder_shares"] * entry["remainder_price"]
    assert total == pytest.approx(100 * 2.00 + 300 * 3.00)


def test_a_ledger_heavier_than_the_broker_offers_nothing_to_import(client, monkeypatch):
    """The opposite problem -- a double entry or a wrong quantity. Importing
    cannot fix it, and offering a negative remainder would make it worse, so
    the row stays visible as a difference with nothing to tick.
    """
    from market_lab.dashboard_api import moomoo_routes, portfolio_routes

    portfolio_routes._db.insert_trade(
        ticker="KCN.AX", side="BUY", trade_date="2026-08-20", shares=900, price=2.0,
    )
    monkeypatch.setattr(
        moomoo_routes, "deals",
        lambda **kw: {
            "deals": [_deal("AU.KCN", "2026-08-20", "BUY", 400, 2.0)],
            "requested": {"start": "2026-08-01", "end": "2026-08-31"},
            "returned": {"start": "2026-08-20", "end": "2026-08-20"},
            "note": None,
        },
    )

    entry = client.get(
        "/api/portfolio/reconcile", params={"start": "2026-08-01", "end": "2026-08-31"}
    ).json()["differing"][0]

    assert entry["remainder_shares"] is None
    assert entry["remainder_price"] is None


# ---------------------------------------------------------------------------
# Short interest: two regimes behind one envelope
# ---------------------------------------------------------------------------
def test_a_us_ticker_is_now_covered_by_the_moomoo_feed(client, monkeypatch):
    """It used to return `covered: false` on every American name -- ASIC is
    ASX-only. The gateway serves the US report, so the panel fills in."""
    from market_lab.dashboard_api import shorts_routes

    monkeypatch.setattr(shorts_routes, "_us_short_interest", lambda symbol: {
        "symbol": symbol, "covered": True, "reported": True, "source": "moomoo",
        "percent": 9.8, "short_shares": 39e6, "days_to_cover": 1.0,
    })

    body = client.get("/api/shorts", params={"symbol": "MRNA"}).json()

    assert body["covered"] is True
    assert body["source"] == "moomoo"


def test_a_market_neither_feed_covers_still_says_so(client):
    """Mainland listings have neither an ASIC disclosure nor a US report.
    That must stay a 200 with `covered: false`, not an error -- the request
    was fine, the data is simply not sold here."""
    resp = client.get("/api/shorts", params={"symbol": "SH.600000"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["covered"] is False
    assert body["detail"]


def test_split_routes_add_list_and_delete(client, _tmp_db):
    _tmp_db.insert_trade(ticker="ZIP.AX", side="BUY", trade_date="2026-11-20", shares=1000, price=1.69)
    resp = client.post("/api/portfolio/splits", json={"ticker": "zip.ax", "ex_date": "2026-11-23", "ratio": 0.2})
    assert resp.status_code == 200
    listed = client.get("/api/portfolio/splits").json()
    assert listed[0]["ticker"] == "ZIP.AX" and listed[0]["note"] == "1-for-5 consolidation"
    holding = [h for h in client.get("/api/portfolio/holdings").json() if h["ticker"] == "ZIP.AX"][0]
    assert holding["shares"] == 200
    assert client.delete(f"/api/portfolio/splits/{listed[0]['id']}").status_code == 200


def test_a_split_that_strands_a_later_sale_is_refused(client, _tmp_db):
    _tmp_db.insert_trade(ticker="ZIP.AX", side="BUY", trade_date="2026-11-20", shares=1000, price=1.69)
    _tmp_db.insert_trade(ticker="ZIP.AX", side="SELL", trade_date="2026-12-01", shares=900, price=1.80)
    resp = client.post("/api/portfolio/splits", json={"ticker": "ZIP.AX", "ex_date": "2026-11-23", "ratio": 0.2})
    assert resp.status_code == 400 and "short" in resp.json()["detail"]
    assert client.get("/api/portfolio/splits").json() == []

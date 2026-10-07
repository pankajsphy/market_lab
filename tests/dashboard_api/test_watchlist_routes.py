"""The watchlist route, which exists so a picker has something to offer.

The interesting behaviour is the failure mode, not the happy path: a picker
that throws when the file is missing takes the page with it, and the list was
only ever a shortcut.
"""

from fastapi.testclient import TestClient

from market_lab.dashboard_api.app import app

client = TestClient(app)


def test_the_watchlist_is_served_with_each_tickers_market():
    body = client.get("/api/watchlist").json()

    assert body["detail"] is None
    assert len(body["tickers"]) > 0
    first = body["tickers"][0]
    assert set(first) == {"ticker", "market", "name"}
    assert first["ticker"] == first["ticker"].upper()


def test_file_order_is_preserved():
    """Not alphabetical: the file's order is someone's ordering, and a picker
    that re-sorts it throws that away."""
    from market_lab.watchlist import load_watchlist

    served = [t["ticker"] for t in client.get("/api/watchlist").json()["tickers"]]

    assert served == [t.ticker for t in load_watchlist()]


def test_a_missing_watchlist_degrades_the_picker_rather_than_the_page(monkeypatch):
    """A 500 here would break the whole research page over a missing CSV,
    when the control still accepts typing. The list is a shortcut, never a
    restriction, so its absence must not be an error."""
    def missing():
        raise FileNotFoundError("config/watchlist.csv")

    monkeypatch.setattr("market_lab.watchlist.load_watchlist", missing)

    response = client.get("/api/watchlist")

    assert response.status_code == 200
    assert response.json()["tickers"] == []
    assert "FileNotFoundError" in response.json()["detail"]


def test_reading_the_watchlist_never_touches_the_gateway(monkeypatch):
    """A picker that priced its own options would turn opening a page into
    dozens of requests -- the mistake `_option_holdings` already made once."""
    called = []
    monkeypatch.setattr("market_lab.data.router.get_ohlcv",
                        lambda *a, **k: called.append(a) or None)

    client.get("/api/watchlist")

    assert called == []

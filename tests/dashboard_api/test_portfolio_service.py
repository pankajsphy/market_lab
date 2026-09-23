import pandas as pd
import pytest

from market_lab.dashboard_api import portfolio_service as service
from market_lab.portfolio.db import PortfolioDB
from market_lab.portfolio.ledger import OversellError
from market_lab.portfolio.live_prices import LastAndPrevClose


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(db_path=str(tmp_path / "portfolio.db"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    # Every test below either has no open positions or mocks quotes
    # explicitly -- this is a hard backstop against any test accidentally
    # hitting the network/OpenD.
    monkeypatch.setattr(service, "fetch_last_and_prev_close", lambda tickers: {})
    monkeypatch.setattr(service, "fetch_price_history", lambda tickers, start, end: {})


def test_list_holdings_empty_portfolio(db):
    assert service.list_holdings(db) == []


def test_list_holdings_open_position_with_quote(db, monkeypatch):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    monkeypatch.setattr(
        service, "fetch_last_and_prev_close",
        lambda tickers: {"AAPL": LastAndPrevClose(last=110.0, prev_close=105.0)},
    )

    holdings = service.list_holdings(db)
    assert len(holdings) == 1
    row = holdings[0]
    assert row["ticker"] == "AAPL"
    assert row["status"] == "Open"
    assert row["shares"] == 10
    assert row["last_price"] == 110.0
    assert row["avg_cost"] == 100.0
    assert row["total_cost"] == 1000.0
    assert row["market_value"] == 1100.0
    assert row["day_gain_dollar"] == pytest.approx(50.0)  # 10 * (110-105)
    assert row["total_gain_dollar"] == pytest.approx(100.0)  # 1100 - 1000
    assert row["realized_gain"] == 0.0


def test_list_holdings_closed_position_has_no_price_fields(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="AAPL", side="SELL", trade_date="2026-02-01", shares=10, price=120.0)

    holdings = service.list_holdings(db)
    row = holdings[0]
    assert row["status"] == "Closed"
    assert row["last_price"] is None
    assert row["market_value"] is None
    assert row["avg_cost"] is None
    assert row["realized_gain"] == pytest.approx(200.0)


def test_list_holdings_includes_dividend_income(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_dividend(ticker="AAPL", pay_date="2026-02-01", amount=12.5)
    db.insert_dividend(ticker="AAPL", pay_date="2026-05-01", amount=13.5)

    holdings = service.list_holdings(db)
    assert holdings[0]["div_income"] == pytest.approx(26.0)


def test_get_summary_aggregates_across_holdings(db, monkeypatch):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="MSFT", side="BUY", trade_date="2026-01-01", shares=5, price=50.0)
    db.insert_trade(ticker="MSFT", side="SELL", trade_date="2026-01-05", shares=5, price=60.0)
    db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=5000.0)
    monkeypatch.setattr(
        service, "fetch_last_and_prev_close",
        lambda tickers: {"AAPL": LastAndPrevClose(last=110.0, prev_close=108.0)},
    )

    summary = service.get_summary(db)
    # Both tickers are US, so one block -- and cash deposited before the
    # currency column existed is AUD, so it lands in its own.
    usd = next(b for b in summary["by_currency"] if b["currency"] == "USD")
    assert usd["market_value"] == pytest.approx(1100.0)
    assert usd["realized_gl_dollar"] == pytest.approx(50.0)  # MSFT sell
    assert usd["unrealized_gl_dollar"] == pytest.approx(100.0)  # 1100 - 1000

    aud = next(b for b in summary["by_currency"] if b["currency"] == "AUD")
    assert aud["cash"] == 5000.0


def test_the_summary_never_adds_two_currencies_together(db, monkeypatch):
    """The bug this replaced: an ASX holding and a US one were summed into
    one "$" figure -- A$49,554 plus US$88 reported as $49,643, which is a
    balance in no currency at all.
    """
    db.insert_trade(ticker="CBA.AX", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=10.0)
    monkeypatch.setattr(
        service, "fetch_last_and_prev_close",
        lambda tickers: {
            "CBA.AX": LastAndPrevClose(last=100.0, prev_close=100.0),
            "AAPL": LastAndPrevClose(last=10.0, prev_close=10.0),
        },
    )

    blocks = {b["currency"]: b for b in service.get_summary(db)["by_currency"]}

    assert blocks["AUD"]["market_value"] == pytest.approx(1000.0)
    assert blocks["USD"]["market_value"] == pytest.approx(100.0)
    # And nothing anywhere reports the 1100 those would make if added.
    assert "market_value" not in service.get_summary(db)


def test_a_holding_carries_the_currency_its_prices_are_in(db, monkeypatch):
    db.insert_trade(ticker="CBA.AX", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=10.0)
    monkeypatch.setattr(service, "fetch_last_and_prev_close", lambda tickers: {})

    by_ticker = {h["ticker"]: h["currency"] for h in service.list_holdings(db)}

    assert by_ticker == {"CBA.AX": "AUD", "AAPL": "USD"}


def test_add_transaction_persists_and_returns_id(db):
    trade_id = service.add_transaction(
        db, ticker="aapl", side="BUY", trade_date="2026-01-01", shares=10, price=100.0
    )
    trades = db.list_trades()
    assert len(trades) == 1
    assert trades.iloc[0]["id"] == trade_id
    assert trades.iloc[0]["ticker"] == "AAPL"


def test_add_transaction_rejects_oversell_without_persisting(db):
    with pytest.raises(OversellError):
        service.add_transaction(db, ticker="AAPL", side="SELL", trade_date="2026-01-01", shares=10, price=100.0)
    assert db.list_trades().empty


def test_add_transaction_rejects_bad_side(db):
    with pytest.raises(ValueError):
        service.add_transaction(db, ticker="AAPL", side="HOLD", trade_date="2026-01-01", shares=10, price=100.0)
    assert db.list_trades().empty


def test_update_transaction_recomputes_downstream_gain(db):
    id1 = service.add_transaction(db, ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    service.add_transaction(db, ticker="AAPL", side="SELL", trade_date="2026-02-01", shares=10, price=150.0)

    before = service.list_holdings(db)[0]
    assert before["realized_gain"] == pytest.approx(500.0)

    service.update_transaction(db, id1, price=120.0)

    after = service.list_holdings(db)[0]
    assert after["realized_gain"] == pytest.approx(300.0)


def test_update_transaction_rejects_edit_that_introduces_oversell(db):
    id1 = service.add_transaction(db, ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    service.add_transaction(db, ticker="AAPL", side="SELL", trade_date="2026-02-01", shares=10, price=150.0)

    with pytest.raises(OversellError):
        service.update_transaction(db, id1, shares=5)  # now only 5 bought but 10 were sold

    # unchanged
    trades = db.list_trades()
    assert trades[trades["id"] == id1].iloc[0]["shares"] == 10


def test_update_transaction_unknown_id_raises(db):
    with pytest.raises(service.TransactionNotFoundError):
        service.update_transaction(db, 999, price=1.0)


def test_delete_transaction_rejects_deletion_that_strands_a_sell(db):
    id1 = service.add_transaction(db, ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    service.add_transaction(db, ticker="AAPL", side="SELL", trade_date="2026-02-01", shares=10, price=150.0)

    with pytest.raises(OversellError):
        service.delete_transaction(db, id1)
    assert len(db.list_trades()) == 2


def test_delete_transaction_unknown_id_raises(db):
    with pytest.raises(service.TransactionNotFoundError):
        service.delete_transaction(db, 999)


def test_delete_transaction_succeeds_when_safe(db):
    id1 = service.add_transaction(db, ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    service.delete_transaction(db, id1)
    assert db.list_trades().empty


def test_list_transactions_includes_realized_gain_per_row(db):
    service.add_transaction(db, ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    service.add_transaction(db, ticker="AAPL", side="SELL", trade_date="2026-02-01", shares=10, price=150.0)

    rows = service.list_transactions(db)
    buy_row = next(r for r in rows if r["side"] == "BUY")
    sell_row = next(r for r in rows if r["side"] == "SELL")
    assert buy_row["realized_gain"] is None
    assert sell_row["realized_gain"] == pytest.approx(500.0)


def test_dividend_crud(db):
    dividend_id = service.add_dividend(db, ticker="AAPL", pay_date="2026-01-15", amount=10.0)
    assert len(service.list_dividends(db)) == 1

    service.update_dividend(db, dividend_id, amount=20.0)
    assert service.list_dividends(db)[0]["amount"] == 20.0

    service.delete_dividend(db, dividend_id)
    assert service.list_dividends(db) == []

    with pytest.raises(service.TransactionNotFoundError):
        service.delete_dividend(db, dividend_id)


def test_cash_crud(db):
    cash_id = service.add_cash(db, type="DEPOSIT", txn_date="2026-01-01", amount=1000.0)
    assert len(service.list_cash(db)) == 1

    service.update_cash(db, cash_id, amount=2000.0)
    assert service.list_cash(db)[0]["amount"] == 2000.0

    service.delete_cash(db, cash_id)
    assert service.list_cash(db) == []

    with pytest.raises(service.TransactionNotFoundError):
        service.delete_cash(db, cash_id)


def test_get_performance_figure_empty_portfolio_returns_a_figure(db):
    fig = service.get_performance_figure(db, range_key="1M")
    assert fig.layout.template is not None


def test_get_performance_figure_with_trades_and_price_history(db, monkeypatch):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    monkeypatch.setattr(
        service, "fetch_price_history",
        lambda tickers, start, end: {
            "AAPL": pd.Series([100.0, 110.0], index=pd.to_datetime(["2026-01-01", "2026-01-02"]))
        },
    )

    fig = service.get_performance_figure(db, start="2026-01-01", end="2026-01-02")
    assert len(fig.data) == 1
    assert list(fig.data[0].y) == pytest.approx([1000.0, 1100.0])


def test_get_performance_figure_rejects_unknown_range(db):
    with pytest.raises(ValueError):
        service.get_performance_figure(db, range_key="bogus")


def test_get_performance_figure_rejects_start_after_end(db):
    with pytest.raises(ValueError):
        service.get_performance_figure(db, start="2026-02-01", end="2026-01-01")


# ---------------------------------------------------------------------------
# Owner split -- the ledger covers two people, OpenD logs in as one
# ---------------------------------------------------------------------------


def test_two_owners_holding_the_same_ticker_are_two_positions(db):
    """Pooling them would average two different cost bases into a price
    neither person paid, and would make either one's panel wrong.
    """
    service.add_transaction(
        db, ticker="BHP.AX", side="BUY", trade_date="2026-05-01",
        shares=10, price=40.0, owner="Pankaj",
    )
    service.add_transaction(
        db, ticker="BHP.AX", side="BUY", trade_date="2026-05-02",
        shares=10, price=60.0, owner="Shivani",
    )

    holdings = service.list_holdings(db)

    by_owner = {h["owner"]: h for h in holdings if h["ticker"] == "BHP.AX"}
    assert set(by_owner) == {"Pankaj", "Shivani"}
    assert by_owner["Pankaj"]["avg_cost"] == 40.0
    assert by_owner["Shivani"]["avg_cost"] == 60.0


def test_one_owners_shares_cannot_cover_the_others_sell(db):
    """The whole reason ownership partitions the book before the ticker
    does. Without it, Shivani's BHP would silently fund Pankaj's sell.
    """
    service.add_transaction(
        db, ticker="BHP.AX", side="BUY", trade_date="2026-05-01",
        shares=10, price=40.0, owner="Shivani",
    )

    with pytest.raises(OversellError):
        service.add_transaction(
            db, ticker="BHP.AX", side="SELL", trade_date="2026-05-02",
            shares=10, price=45.0, owner="Pankaj",
        )


def test_holdings_can_be_scoped_to_one_owner(db):
    service.add_transaction(
        db, ticker="BHP.AX", side="BUY", trade_date="2026-05-01",
        shares=10, price=40.0, owner="Pankaj",
    )
    service.add_transaction(
        db, ticker="CBA.AX", side="BUY", trade_date="2026-05-01",
        shares=5, price=100.0, owner="Shivani",
    )

    assert [h["ticker"] for h in service.list_holdings(db, owner="Pankaj")] == ["BHP.AX"]
    assert [h["ticker"] for h in service.list_holdings(db, owner="Shivani")] == ["CBA.AX"]


def test_reassigning_a_trade_is_validated_on_the_book_it_leaves(db):
    """Moving a BUY to the other person can strand a SELL that depended on
    it -- the edit has to be replayed on both books, not just the new one.
    """
    buy = service.add_transaction(
        db, ticker="BHP.AX", side="BUY", trade_date="2026-05-01",
        shares=10, price=40.0, owner="Pankaj",
    )
    service.add_transaction(
        db, ticker="BHP.AX", side="SELL", trade_date="2026-05-02",
        shares=10, price=45.0, owner="Pankaj",
    )

    with pytest.raises(OversellError):
        service.update_transaction(db, buy, owner="Shivani")


def test_existing_rows_default_to_the_primary_owner(db):
    """The migration's choice: pre-split rows predate the split and belong
    to the original account holder, to be reassigned in the dashboard.
    """
    db.insert_trade(ticker="BHP.AX", side="BUY", trade_date="2026-05-01", shares=1, price=40.0)

    assert db.list_trades()["owner"].tolist() == ["Pankaj"]

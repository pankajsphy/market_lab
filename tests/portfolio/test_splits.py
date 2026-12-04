"""Splits and consolidations: trades stay as executed, the ledger replays them
in post-split shares, and yfinance's history fills the table."""

from datetime import date

import pandas as pd
import pytest

from market_lab.dashboard_api import portfolio_service as service
from market_lab.portfolio import ledger, splits
from market_lab.portfolio.db import PortfolioDB
from market_lab.portfolio.ledger import OversellError


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(db_path=str(tmp_path / "portfolio.db"))


def _zip_book(db):
    """ZIP.AX: 3,300 bought before the 1-for-5 consolidation, 660 sold after it."""
    db.insert_trade(ticker="ZIP.AX", side="BUY", trade_date="2026-10-28", shares=2300, price=1.80, owner="Shivani")
    db.insert_trade(ticker="ZIP.AX", side="BUY", trade_date="2026-11-20", shares=1000, price=1.69, owner="Shivani")
    db.insert_trade(ticker="ZIP.AX", side="SELL", trade_date="2026-12-04", shares=660, price=9.45, owner="Shivani")


def _position(df):
    return ledger.compute_holdings(ledger.group_trades_by_ticker(df))[0]


def test_without_the_split_the_post_split_sale_leaves_phantom_shares(db):
    _zip_book(db)
    assert _position(db.list_trades()).shares == 2640


def test_the_split_restates_earlier_trades_and_closes_the_position(db):
    _zip_book(db)
    db.upsert_split(ticker="zip.ax", ex_date="2026-11-23", ratio=0.2)
    adjusted = db.list_trades(adjusted=True)
    assert adjusted["shares"].tolist() == [460, 200, 660]
    assert adjusted["price"].round(4).tolist() == [9.0, 8.45, 9.45]
    assert adjusted["split_factor"].tolist() == [0.2, 0.2, 1.0]
    pos = _position(adjusted)
    assert pos.status == "Closed" and pos.shares == 0
    # Cost is unchanged by the restatement: 2300*1.80 + 1000*1.69 = 5830.
    assert pos.realized_gain == pytest.approx(660 * 9.45 - 5830)


def test_recorded_trades_are_never_rewritten(db):
    _zip_book(db)
    db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.2)
    assert db.list_trades()["shares"].tolist() == [2300, 1000, 660]


def test_splits_compound_and_only_touch_their_ticker(db):
    db.insert_trade(ticker="ABC", side="BUY", trade_date="2026-01-05", shares=100, price=40.0)
    db.insert_trade(ticker="XYZ", side="BUY", trade_date="2026-01-05", shares=100, price=10.0)
    db.upsert_split(ticker="ABC", ex_date="2026-03-01", ratio=2.0)
    db.upsert_split(ticker="ABC", ex_date="2026-06-01", ratio=3.0)
    adjusted = db.list_trades(adjusted=True).set_index("ticker")
    assert adjusted.loc["ABC", "shares"] == 600 and adjusted.loc["ABC", "price"] == pytest.approx(40 / 6)
    assert adjusted.loc["XYZ", "shares"] == 100


def test_upsert_updates_the_same_ex_date(db):
    first = db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.5)
    second = db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.2)
    assert first == second and db.list_splits()["ratio"].tolist() == [0.2]
    with pytest.raises(ValueError):
        db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-24", ratio=0)


def test_transactions_show_what_was_executed_with_the_factor(db):
    _zip_book(db)
    db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.2)
    rows = service.list_transactions(db, ticker="ZIP.AX", owner="Shivani")
    assert [r["shares"] for r in rows] == [2300, 1000, 660]
    assert [r["split_factor"] for r in rows] == [0.2, 0.2, 1.0]
    assert rows[-1]["realized_gain"] == pytest.approx(660 * 9.45 - 5830)


def test_oversell_checks_use_post_split_shares(db):
    _zip_book(db)
    db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.2)
    # Only 660 post-split shares ever existed, and all are sold.
    with pytest.raises(OversellError):
        service.add_transaction(db, ticker="ZIP.AX", side="SELL", trade_date="2026-12-05",
                                shares=100, price=9.5, owner="Shivani")


def test_sync_records_splits_since_the_first_trade_only(db):
    _zip_book(db)
    db.insert_trade(ticker="NFLX261002P69000", side="BUY", trade_date="2026-09-01", shares=1, price=0.5)
    history = pd.Series([0.1, 0.2, 0.25], index=pd.to_datetime(["2015-07-30", "2026-11-23", "2027-01-10"]))
    looked_up = []

    def fetch(ticker):
        looked_up.append(ticker)
        return history

    added = splits.sync_from_yfinance(db, fetch=fetch, today=date(2026, 12, 4))
    assert looked_up == ["ZIP.AX"]                       # option contracts are not looked up
    assert added == [{"ticker": "ZIP.AX", "ex_date": "2026-11-23", "ratio": 0.2, "note": "1-for-5 consolidation"}]
    assert splits.sync_from_yfinance(db, fetch=fetch, today=date(2026, 12, 4)) == []   # idempotent


def test_sync_never_overrides_a_manual_entry(db):
    _zip_book(db)
    db.upsert_split(ticker="ZIP.AX", ex_date="2026-11-23", ratio=0.25, source="manual")
    splits.sync_from_yfinance(db, fetch=lambda t: pd.Series([0.2], index=pd.to_datetime(["2026-11-23"])),
                              today=date(2026, 12, 4))
    assert db.list_splits()["ratio"].tolist() == [0.25]


def test_describe():
    assert splits.describe(0.2) == "1-for-5 consolidation"
    assert splits.describe(2.0) == "2-for-1 split"

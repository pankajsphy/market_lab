import pytest

from market_lab.portfolio.db import DEFAULT_CASH_OWNER, PortfolioDB


@pytest.fixture
def db(tmp_path):
    return PortfolioDB(db_path=str(tmp_path / "portfolio.db"))


def test_insert_and_list_trade(db):
    trade_id = db.insert_trade(ticker="aapl", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    trades = db.list_trades()
    assert len(trades) == 1
    row = trades.iloc[0]
    assert row["id"] == trade_id
    assert row["ticker"] == "AAPL"  # normalized to upper
    assert row["side"] == "BUY"
    assert row["shares"] == 10
    assert row["commission"] == 0.0


def test_insert_trade_validation(db):
    with pytest.raises(ValueError):
        db.insert_trade(ticker="AAPL", side="HOLD", trade_date="2026-01-01", shares=10, price=100.0)
    with pytest.raises(ValueError):
        db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=-1, price=100.0)
    with pytest.raises(ValueError):
        db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=1, price=-1)


def test_a_zero_price_is_allowed_for_a_free_share(db):
    """Brokers hand out promotional shares. They are real holdings acquired
    at no cost, and forcing a nominal price onto them would invent a cost
    basis -- overstating what was paid and understating the eventual gain.
    """
    trade_id = db.insert_trade(
        ticker="TSLA", side="BUY", trade_date="2026-01-01", shares=0.01, price=0.0,
        note="promotional grant",
    )

    assert db.list_trades().loc[0, "price"] == 0.0
    assert trade_id


def test_update_trade(db):
    trade_id = db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.update_trade(trade_id, price=105.0, shares=12)
    row = db.list_trades().iloc[0]
    assert row["price"] == 105.0
    assert row["shares"] == 12


def test_update_unknown_trade_raises(db):
    with pytest.raises(KeyError):
        db.update_trade(999, price=1.0)


def test_update_trade_unknown_field_raises(db):
    trade_id = db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    with pytest.raises(ValueError):
        db.update_trade(trade_id, bogus_field=1)


def test_delete_trade(db):
    trade_id = db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.delete_trade(trade_id)
    assert db.list_trades().empty


def test_delete_unknown_trade_raises(db):
    with pytest.raises(KeyError):
        db.delete_trade(999)


def test_list_trades_filters_by_ticker(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="MSFT", side="BUY", trade_date="2026-01-01", shares=5, price=200.0)
    aapl_only = db.list_trades(ticker="aapl")
    assert len(aapl_only) == 1
    assert aapl_only.iloc[0]["ticker"] == "AAPL"


def test_dividend_crud_roundtrip(db):
    div_id = db.insert_dividend(ticker="aapl", pay_date="2026-01-15", amount=12.5)
    divs = db.list_dividends()
    assert len(divs) == 1
    assert divs.iloc[0]["ticker"] == "AAPL"

    db.update_dividend(div_id, amount=15.0)
    assert db.list_dividends().iloc[0]["amount"] == 15.0

    db.delete_dividend(div_id)
    assert db.list_dividends().empty

    with pytest.raises(KeyError):
        db.delete_dividend(div_id)


def test_cash_crud_and_balance(db):
    deposit_id = db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=1000.0)
    db.insert_cash(type="WITHDRAWAL", txn_date="2026-01-10", amount=200.0)
    assert db.cash_balance() == pytest.approx(800.0)

    db.update_cash(deposit_id, amount=1500.0)
    assert db.cash_balance() == pytest.approx(1300.0)

    with pytest.raises(ValueError):
        db.insert_cash(type="BOGUS", txn_date="2026-01-01", amount=1.0)


def test_cash_balance_empty_is_zero(db):
    assert db.cash_balance() == 0.0


def test_get_positions_reflects_ledger_replay(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    db.insert_trade(ticker="MSFT", side="BUY", trade_date="2026-01-01", shares=5, price=50.0)
    db.insert_trade(ticker="MSFT", side="SELL", trade_date="2026-01-05", shares=5, price=60.0)

    positions = db.get_positions()
    assert set(positions["ticker"]) == {"AAPL"}  # MSFT fully closed, excluded
    row = positions.iloc[0]
    assert row["shares"] == 10
    assert row["avg_price"] == 100.0


def test_get_positions_empty_when_no_trades(db):
    positions = db.get_positions()
    assert positions.empty


def test_insert_trade_creates_a_backup(db):
    assert db.list_backups() == []
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    backups = db.list_backups()
    assert len(backups) == 1
    assert backups[0].exists()


def test_update_and_delete_trade_each_create_a_backup(db):
    trade_id = db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    assert len(db.list_backups()) == 1

    db.update_trade(trade_id, price=105.0)
    assert len(db.list_backups()) == 2

    db.delete_trade(trade_id)
    assert len(db.list_backups()) == 3


def test_failed_update_does_not_create_a_backup(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    n_before = len(db.list_backups())

    with pytest.raises(KeyError):
        db.update_trade(999, price=1.0)

    assert len(db.list_backups()) == n_before


def test_dividend_and_cash_mutations_create_backups(db):
    n0 = len(db.list_backups())
    dividend_id = db.insert_dividend(ticker="AAPL", pay_date="2026-01-01", amount=10.0)
    n1 = len(db.list_backups())
    assert n1 == n0 + 1

    db.update_dividend(dividend_id, amount=20.0)
    assert len(db.list_backups()) == n1 + 1

    db.delete_dividend(dividend_id)
    assert len(db.list_backups()) == n1 + 2

    cash_id = db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0)
    n_after_cash_insert = len(db.list_backups())
    db.update_cash(cash_id, amount=200.0)
    db.delete_cash(cash_id)
    assert len(db.list_backups()) == n_after_cash_insert + 2


def test_backups_are_pruned_to_max_backups(tmp_path):
    db = PortfolioDB(db_path=str(tmp_path / "portfolio.db"), max_backups=3)
    for i in range(5):
        db.insert_trade(ticker="AAPL", side="BUY", trade_date=f"2026-01-{i + 1:02d}", shares=1, price=1.0)
    assert len(db.list_backups()) == 3


def test_restore_backup_recovers_prior_state(db):
    db.insert_trade(ticker="AAPL", side="BUY", trade_date="2026-01-01", shares=10, price=100.0)
    snapshot = db.list_backups()[-1]  # state right after that single trade

    db.insert_trade(ticker="MSFT", side="BUY", trade_date="2026-01-02", shares=5, price=50.0)
    assert len(db.list_trades()) == 2

    db.restore_backup(snapshot)
    assert len(db.list_trades()) == 1
    assert db.list_trades().iloc[0]["ticker"] == "AAPL"


def test_restore_backup_rejects_path_outside_backup_dir(db, tmp_path):
    rogue = tmp_path / "not_a_backup.db"
    rogue.write_bytes(b"")
    with pytest.raises(ValueError):
        db.restore_backup(rogue)


def test_restore_backup_rejects_missing_file(db):
    missing = db.backup_dir / "portfolio_does_not_exist.db"
    with pytest.raises(FileNotFoundError):
        db.restore_backup(missing)


def test_cash_defaults_to_the_primary_owner(db):
    cash_id = db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0)
    row = db.list_cash().iloc[0]
    assert row["id"] == cash_id
    assert row["owner"] == DEFAULT_CASH_OWNER


def test_cash_records_the_owner_it_was_given(db):
    db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0, owner="Shivani")
    db.insert_cash(type="DEPOSIT", txn_date="2026-01-02", amount=50.0, owner="Pankaj")
    assert db.list_cash()["owner"].tolist() == ["Shivani", "Pankaj"]


def test_cash_rejects_an_unknown_owner(db):
    # The dashboard renders one panel per owner, so a stray value would show
    # up as a phantom panel rather than an error.
    with pytest.raises(ValueError):
        db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0, owner="Nobody")

    cash_id = db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0)
    with pytest.raises(ValueError):
        db.update_cash(cash_id, owner="Nobody")


def test_cash_owner_can_be_reassigned(db):
    cash_id = db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0)
    db.update_cash(cash_id, owner="Shivani")
    assert db.list_cash().iloc[0]["owner"] == "Shivani"


def test_balance_is_the_household_total_across_owners(db):
    db.insert_cash(type="DEPOSIT", txn_date="2026-01-01", amount=100.0, owner="Pankaj")
    db.insert_cash(type="DEPOSIT", txn_date="2026-01-02", amount=250.0, owner="Shivani")
    db.insert_cash(type="WITHDRAWAL", txn_date="2026-01-03", amount=50.0, owner="Shivani")
    assert db.cash_balance() == 300.0


def test_pre_owner_databases_are_migrated_with_rows_attributed_to_the_primary_owner(tmp_path):
    """Cash predating the per-person split belongs to the original single
    account holder, so ADD COLUMN's default backfills it rather than leaving
    NULLs the UI would have to special-case.
    """
    import sqlite3

    path = tmp_path / "legacy.db"
    # The pre-split schema, exactly as it shipped -- no `owner` column.
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE cash_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL CHECK(type IN ('DEPOSIT','WITHDRAWAL')),
                txn_date TEXT NOT NULL,
                amount REAL NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO cash_transactions (type, txn_date, amount, note, created_at) "
            "VALUES ('DEPOSIT', '2026-01-01', 400.0, NULL, '2026-01-01T00:00:00+00:00')"
        )

    migrated = PortfolioDB(db_path=str(path))
    rows = migrated.list_cash()

    assert list(rows["owner"]) == [DEFAULT_CASH_OWNER]
    assert migrated.cash_balance() == 400.0  # balance untouched by the migration

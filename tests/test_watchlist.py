import pytest

from market_lab.watchlist import DEFAULT_WATCHLIST, load_watchlist


def _write(tmp_path, text):
    path = tmp_path / "watchlist.csv"
    path.write_text(text)
    return path


def test_loads_tickers_and_infers_a_blank_market(tmp_path):
    path = _write(tmp_path, "ticker,market,name,notes\nAAPL,,Apple,\nKCN.AX,,,gold\n")

    entries = load_watchlist(path)

    assert [e.ticker for e in entries] == ["AAPL", "KCN.AX"]
    assert entries[0].market == "US" and entries[0].name == "Apple"
    assert entries[1].market == "AU" and entries[1].notes == "gold"


def test_explicit_market_column_wins(tmp_path):
    path = _write(tmp_path, "ticker,market\n00700,HK\n")

    assert load_watchlist(path)[0].market == "HK"


def test_deduplicates_and_upcases_in_file_order(tmp_path):
    path = _write(tmp_path, "ticker\naapl\nMSFT\nAAPL\n\n")

    assert [e.ticker for e in load_watchlist(path)] == ["AAPL", "MSFT"]


def test_rejects_a_file_without_a_ticker_column(tmp_path):
    path = _write(tmp_path, "symbol,market\nAAPL,US\n")

    with pytest.raises(ValueError, match="ticker"):
        load_watchlist(path)


def test_missing_file_is_an_explicit_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_watchlist(tmp_path / "nope.csv")


def test_the_shipped_watchlist_loads():
    entries = load_watchlist(DEFAULT_WATCHLIST)

    assert len(entries) > 50
    assert {e.market for e in entries} == {"US", "AU"}

import textwrap

from market_lab.screener.universe import load_universe


def test_load_universe_resolves_nasdaq_and_asx(tmp_path):
    asx_csv = tmp_path / "asx_watchlist.csv"
    asx_csv.write_text("ticker\nBHP.AX\nCBA.AX\n")

    config = tmp_path / "universe.yaml"
    config.write_text(
        textwrap.dedent(
            f"""
            nasdaq:
              seed_tickers: [AAPL, MSFT]
              extra_tickers: [NVDA]
            asx:
              watchlist_file: {asx_csv}
            """
        )
    )

    tickers = load_universe(config)

    assert [t.ticker for t in tickers] == ["AAPL", "MSFT", "NVDA", "BHP.AX", "CBA.AX"]
    assert [t.market for t in tickers] == ["NASDAQ", "NASDAQ", "NASDAQ", "ASX", "ASX"]


def test_load_universe_marks_asx_entries_as_filter_bypassed(tmp_path):
    asx_csv = tmp_path / "asx_watchlist.csv"
    asx_csv.write_text("ticker\nBHP.AX\n")

    config = tmp_path / "universe.yaml"
    config.write_text(
        textwrap.dedent(
            f"""
            nasdaq:
              seed_tickers: [AAPL]
            asx:
              watchlist_file: {asx_csv}
            """
        )
    )

    tickers = load_universe(config)

    by_ticker = {t.ticker: t for t in tickers}
    assert by_ticker["AAPL"].bypass_filters is False
    assert by_ticker["BHP.AX"].bypass_filters is True


def test_load_universe_deduplicates_case_insensitively(tmp_path):
    asx_csv = tmp_path / "asx_watchlist.csv"
    asx_csv.write_text("ticker\n")

    config = tmp_path / "universe.yaml"
    config.write_text(
        textwrap.dedent(
            f"""
            nasdaq:
              seed_tickers: [AAPL, aapl]
              extra_tickers: [AAPL]
            asx:
              watchlist_file: {asx_csv}
            """
        )
    )

    tickers = load_universe(config)

    assert [t.ticker for t in tickers] == ["AAPL"]


def test_load_universe_missing_asx_watchlist_raises(tmp_path):
    config = tmp_path / "universe.yaml"
    config.write_text(
        textwrap.dedent(
            f"""
            nasdaq:
              seed_tickers: [AAPL]
            asx:
              watchlist_file: {tmp_path / "does_not_exist.csv"}
            """
        )
    )

    try:
        load_universe(config)
        assert False, "expected FileNotFoundError"
    except FileNotFoundError:
        pass

import pytest

from market_lab.data import benchmarks


@pytest.mark.parametrize("symbol, sector, expected", [
    ("4DX.AX", "Healthcare", "^AXHJ"),
    ("LTR.AX", "Basic Materials", "^AXMJ"),
    ("CBA.AX", "Financial Services", "^AXFJ"),
    ("AAPL", "Technology", "XLK"),
    ("US.JPM", "Financial Services", "XLF"),
])
def test_a_stock_is_measured_against_its_own_sector(symbol, sector, expected):
    b = benchmarks.benchmark_for(symbol, sector)
    assert b.symbol == expected and not b.broad


@pytest.mark.parametrize("symbol, broad", [("ZIP.AX", "^AXJO"), ("ZIP", "SPY")])
def test_an_unknown_sector_falls_back_to_the_market_and_says_so(symbol, broad):
    b = benchmarks.benchmark_for(symbol, "Shell Companies")
    assert b.symbol == broad and b.broad


def test_profiles_are_cached_and_a_failed_lookup_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(benchmarks, "_CACHE", tmp_path / "sectors.json")
    calls = []

    class Ticker:
        def __init__(self, symbol):
            calls.append(symbol)

        @property
        def info(self):
            return {"sector": "Energy", "industry": "Oil & Gas"}

    import yfinance
    monkeypatch.setattr(yfinance, "Ticker", Ticker)
    assert benchmarks.profile("US.XOM")["sector"] == "Energy"
    assert benchmarks.profile("XOM")["sector"] == "Energy"
    assert calls == ["XOM"]

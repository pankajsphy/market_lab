import datetime as dt

import pandas as pd

from market_lab.data import router


def test_market_of_detects_opend_supported_prefixes():
    assert router.market_of("US.AAPL") == "US"
    assert router.market_of("HK.00700") == "HK"
    assert router.market_of("SH.600000") == "SH"
    assert router.market_of("SZ.000001") == "SZ"


def test_market_of_detects_asx():
    assert router.market_of("KCN.AX") == "AU"
    assert router.market_of("AU.KCN") == "AU"


def test_market_of_defaults_to_us_for_bare_ticker():
    assert router.market_of("AAPL") == "US"


def test_to_futu_code_qualifies_bare_ticker():
    assert router._to_futu_code("AAPL", "US") == "US.AAPL"
    assert router._to_futu_code("US.AAPL", "US") == "US.AAPL"


def test_to_yfinance_symbol_appends_ax_suffix_for_au_market():
    assert router._to_yfinance_symbol("KCN", "AU") == "KCN.AX"
    assert router._to_yfinance_symbol("AU.KCN", "AU") == "KCN.AX"
    assert router._to_yfinance_symbol("KCN.AX", "AU") == "KCN.AX"


def test_get_ohlcv_routes_us_symbol_through_moomoo_client(monkeypatch):
    calls = {}

    class FakeClient:
        def connect(self):
            calls["connected"] = True

        def close(self):
            calls["closed"] = True

        def get_historical_klines(self, code, *, ktype, start, end):
            calls["code"] = code
            calls["ktype"] = ktype
            return pd.DataFrame({"open": [1.0]})

    monkeypatch.setattr(router, "MoomooClient", FakeClient)

    df = router.get_ohlcv("AAPL", ktype="daily", end=dt.date(2026, 8, 15))

    assert calls["code"] == "US.AAPL"
    assert calls["connected"] and calls["closed"]
    assert not df.empty


def test_get_ohlcv_routes_asx_symbol_through_yfinance(monkeypatch):
    calls = {}

    def fake_fetch(symbol, *, start, end, interval, tz):
        calls["symbol"] = symbol
        calls["interval"] = interval
        return pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [1]})

    def fail_if_called(*a, **k):
        raise AssertionError("MoomooClient should not be used for an AU symbol")

    monkeypatch.setattr(router, "fetch_from_yfinance", fake_fetch)
    monkeypatch.setattr(router, "MoomooClient", fail_if_called)

    df = router.get_ohlcv("KCN.AX", ktype="15min", end=dt.date(2026, 8, 15))

    assert calls["symbol"] == "KCN.AX"
    assert calls["interval"] == "15m"
    assert not df.empty


def test_get_ohlcv_resamples_4h_for_yfinance_path(monkeypatch):
    resample_calls = {}

    def fake_fetch(symbol, *, start, end, interval, tz):
        assert interval == "60m"
        idx = pd.date_range("2026-08-01", periods=8, freq="h", tz=tz)
        return pd.DataFrame(
            {"open": range(8), "high": range(8), "low": range(8), "close": range(8), "volume": [1] * 8}, index=idx
        )

    def fake_resample(df, rule):
        resample_calls["rule"] = rule
        return df

    monkeypatch.setattr(router, "fetch_from_yfinance", fake_fetch)
    monkeypatch.setattr(router, "resample_ohlcv", fake_resample)

    router.get_ohlcv("KCN.AX", ktype="4h", end=dt.date(2026, 8, 15))

    assert resample_calls["rule"] == "4h"

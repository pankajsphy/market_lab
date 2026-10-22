import pandas as pd
import pytz

from market_lab.data import yfinance_source


def test_fetch_ohlcv_explicitly_requests_adjusted_prices(monkeypatch):
    seen = {}
    def fake_download(*args, **kwargs):
        seen.update(kwargs)
        return _fake_yf_download(columns=["Open", "High", "Low", "Close", "Volume"])
    monkeypatch.setattr(yfinance_source.yf, "download", fake_download)
    yfinance_source.fetch_ohlcv("BHP.AX", start="2026-01-01", end="2026-01-02")
    assert seen["auto_adjust"] is True


def test_default_timezone_detects_asx_suffix():
    assert yfinance_source.default_timezone("KCN.AX").zone == "Australia/Sydney"
    assert yfinance_source.default_timezone("AAPL").zone == "America/New_York"


def _fake_yf_download(*, columns):
    idx = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    return pd.DataFrame(
        {c: [1.0, 2.0, 3.0] for c in columns},
        index=idx,
    )


def test_fetch_ohlcv_normalizes_columns_and_converts_timezone(monkeypatch):
    def fake_download(symbol, start, end, interval, progress, auto_adjust):
        return _fake_yf_download(columns=["Open", "High", "Low", "Close", "Volume"])

    monkeypatch.setattr(yfinance_source.yf, "download", fake_download)

    df = yfinance_source.fetch_ohlcv("AAPL", start="2026-01-01", end="2026-01-02", interval="60m")

    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert str(df.index.tz) == "America/New_York"


def test_fetch_ohlcv_flattens_multiindex_columns(monkeypatch):
    def fake_download(symbol, start, end, interval, progress, auto_adjust):
        idx = pd.date_range("2026-01-01", periods=2, freq="h", tz="UTC")
        cols = pd.MultiIndex.from_product([["Open", "High", "Low", "Close", "Volume"], [symbol]])
        return pd.DataFrame([[1, 2, 3, 4, 5], [1, 2, 3, 4, 5]], index=idx, columns=cols)

    monkeypatch.setattr(yfinance_source.yf, "download", fake_download)

    df = yfinance_source.fetch_ohlcv("AAPL", start="2026-01-01", end="2026-01-02")
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]


def test_fetch_ohlcv_returns_empty_df_untouched(monkeypatch):
    monkeypatch.setattr(yfinance_source.yf, "download", lambda *a, **k: pd.DataFrame())
    df = yfinance_source.fetch_ohlcv("AAPL", start="2026-01-01", end="2026-01-02")
    assert df.empty


def test_resample_ohlcv_aggregates_correctly():
    idx = pd.date_range("2026-01-01", periods=4, freq="h")
    df = pd.DataFrame(
        {
            "open": [10.0, 11.0, 12.0, 13.0],
            "high": [10.5, 11.5, 12.5, 13.5],
            "low": [9.5, 10.5, 11.5, 12.5],
            "close": [10.2, 11.2, 12.2, 13.2],
            "volume": [100, 200, 300, 400],
        },
        index=idx,
    )
    out = yfinance_source.resample_ohlcv(df, "4h")

    assert len(out) == 1
    row = out.iloc[0]
    assert row["open"] == 10.0
    assert row["high"] == 13.5
    assert row["low"] == 9.5
    assert row["close"] == 13.2
    assert row["volume"] == 1000

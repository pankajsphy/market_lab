import datetime as dt

import pandas as pd
import pytest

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

        def get_historical_klines(self, code, *, ktype, start, end, max_count, **kwargs):
            calls["code"] = code
            calls["ktype"] = ktype
            calls["max_count"] = max_count
            return pd.DataFrame({"open": [1.0]})

    monkeypatch.setattr(router, "MoomooClient", FakeClient)

    df = router.get_ohlcv("AAPL", ktype="daily", end=dt.date(2026, 8, 15))

    assert calls["code"] == "US.AAPL"
    assert calls["connected"] and calls["closed"]
    assert not df.empty


def test_get_ohlcv_asks_opend_for_the_whole_lookback_window(monkeypatch):
    """MoomooClient defaults to max_count=180 and Moomoo paginates forward
    from `start`, so a router request that doesn't raise the cap gets the
    *oldest* 180 bars of the window instead of the most recent ones.
    """
    calls = {}

    class FakeClient:
        def connect(self):
            pass

        def close(self):
            pass

        def get_historical_klines(self, code, *, ktype, start, end, max_count, **kwargs):
            calls["max_count"] = max_count
            return pd.DataFrame({"open": [1.0]})

    monkeypatch.setattr(router, "MoomooClient", FakeClient)

    router.get_ohlcv("AAPL", ktype="daily", lookback_days=730, end=dt.date(2026, 8, 15))
    # ~520 trading days in 730 calendar days, and never below the client default.
    assert calls["max_count"] > 500

    router.get_ohlcv("AAPL", ktype="15min", lookback_days=180, end=dt.date(2026, 8, 15))
    # 26 bars/session x ~128 sessions -- the old 180-bar default covered 7 of them.
    assert calls["max_count"] > 3000


def test_get_ohlcv_clamps_over_long_yfinance_intraday_lookback(monkeypatch):
    """yfinance rejects (rather than truncates) an intraday request past its
    trailing window, returning an empty frame with the reason on stderr.
    """
    calls = {}

    def fake_fetch(symbol, *, start, end, interval, tz):
        calls["days"] = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
        return pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0], "volume": [1]})

    monkeypatch.setattr(router, "fetch_from_yfinance", fake_fetch)

    with pytest.warns(UserWarning, match="clamping"):
        router.get_ohlcv("KCN.AX", ktype="15min", lookback_days=365, end=dt.date(2026, 8, 15))
    assert calls["days"] <= 57  # 55-day window, +1 day of `end` padding

    # A daily request has no such cap and must pass through untouched.
    router.get_ohlcv("KCN.AX", ktype="daily", lookback_days=365, end=dt.date(2026, 8, 15))
    assert calls["days"] >= 365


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


# ---------------------------------------------------------------------------
# Extended hours
# ---------------------------------------------------------------------------
def test_regular_hours_passes_no_session_flags_at_all():
    """The default must produce a byte-identical request to every call made
    before this parameter existed."""
    from market_lab.data.moomoo_client import _session_kwargs

    assert _session_kwargs("K_15M", "rth") == {}
    assert _session_kwargs("K_15M", None) == {}


def test_extended_hours_actually_sets_the_flags():
    """Regression for a real bug: the kwargs were computed and then never
    passed to `request_history_kline`, so every ETH request silently
    returned regular-hours bars while every guard still passed.
    """
    from market_lab.data.moomoo_client import _session_kwargs

    kwargs = _session_kwargs("K_15M", "eth")

    assert kwargs["extended_time"] is True
    assert kwargs["session"] is not None


def test_extended_hours_reaches_the_gateway_call(monkeypatch):
    """The other half of that regression: assert on what the client actually
    sends, not on what it computes."""
    from market_lab.data import moomoo_client

    sent = {}

    class _Ctx:
        def request_history_kline(self, **kwargs):
            sent.update(kwargs)
            return 0, pd.DataFrame([{
                "time_key": "2026-09-15 09:30:00", "open": 1.0, "high": 1.0,
                "low": 1.0, "close": 1.0, "volume": 1.0,
            }]), None

    client = moomoo_client.MoomooClient()
    client.quote_ctx = _Ctx()
    client.get_historical_klines("US.AAPL", ktype="K_15M", start="2026-09-15",
                                 end="2026-09-19", session="eth")

    assert sent.get("extended_time") is True


@pytest.mark.parametrize("ktype", ["K_DAY", "K_WEEK", "K_MON"])
def test_extended_hours_is_refused_on_daily_and_coarser(ktype):
    """Measured: `extended_time=True` leaves a daily bar byte-identical, so
    allowing it would hand regular-hours data to a caller who explicitly
    asked for extended -- and they would conclude extended hours change
    nothing.
    """
    from market_lab.data.moomoo_client import _session_kwargs

    with pytest.raises(ValueError, match="meaningless"):
        _session_kwargs(ktype, "eth")


def test_an_unknown_session_is_refused():
    from market_lab.data.moomoo_client import _session_kwargs

    with pytest.raises(ValueError, match="rth"):
        _session_kwargs("K_15M", "overnight")


def test_the_bar_allowance_is_scaled_for_extended_hours():
    """`estimate_bar_count` counts regular sessions, so an unscaled ETH
    request is truncated to a regular-hours number of bars -- which looks
    exactly like "extended hours returned nothing extra"."""
    from market_lab.data.router import _opend_max_count

    assert _opend_max_count("15min", 30, "eth") > _opend_max_count("15min", 30, "rth")


def test_an_asx_symbol_asking_for_extended_hours_warns_rather_than_raising(monkeypatch):
    """yfinance has no extended-hours feed. Degrading with a note matches how
    `max_lookback_days` already handles what a source cannot serve."""
    import warnings

    from market_lab.data import router

    monkeypatch.setattr(router, "fetch_from_yfinance", lambda *a, **k: pd.DataFrame())

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        router.get_ohlcv("ZIP.AX", ktype="15min", lookback_days=5, session="eth")

    assert any("extended-hours" in str(w.message) for w in caught)


def _one_bar():
    return pd.DataFrame([{"time_key": "2026-10-21 00:00:00", "open": 1.0, "high": 1.0,
                          "low": 1.0, "close": 1.0, "volume": 1.0}])


def test_candlestick_requests_draw_from_the_shared_kline_budget(monkeypatch):
    """The 60-per-30s limit was measured and recorded but never applied, so a
    background task could spend it and the Portfolio page got a 500."""
    from market_lab.data import moomoo_client

    acquired = []

    class _Pace:
        def acquire(self):
            acquired.append(1)

        def forget(self):
            pass

    monkeypatch.setattr(moomoo_client, "limiter", lambda family: _Pace() if family == "kline" else None)

    class _Ctx:
        def request_history_kline(self, **kwargs):
            return 0, _one_bar(), None

    client = moomoo_client.MoomooClient()
    client.quote_ctx = _Ctx()
    client.get_historical_klines("US.AAPL", ktype="K_DAY", start="2026-10-20", end="2026-10-21")
    client.get_historical_klines("US.AAPL", ktype="K_DAY", max_count=1)

    assert len(acquired) == 2


def test_a_candlestick_refusal_is_retried_once_after_a_window(monkeypatch):
    from market_lab.data import moomoo_client

    monkeypatch.setattr(moomoo_client.time, "sleep", lambda s: None)
    replies = [(-1, "Get Historical Candlestick request failed due to high frequency. "
                    "Maximum 60 times per 30 seconds.", None),
               (0, _one_bar(), None)]

    class _Ctx:
        def request_history_kline(self, **kwargs):
            return replies.pop(0)

    client = moomoo_client.MoomooClient()
    client.quote_ctx = _Ctx()
    df = client.get_historical_klines("US.AAPL", ktype="K_DAY", start="2026-10-20", end="2026-10-21")

    assert len(df) == 1 and not replies


def test_a_second_candlestick_refusal_still_raises(monkeypatch):
    from market_lab.data import moomoo_client

    monkeypatch.setattr(moomoo_client.time, "sleep", lambda s: None)

    class _Ctx:
        def request_history_kline(self, **kwargs):
            return -1, "request failed due to high frequency.", None

    client = moomoo_client.MoomooClient()
    client.quote_ctx = _Ctx()
    with pytest.raises(RuntimeError, match="high frequency"):
        client.get_historical_klines("US.AAPL", ktype="K_DAY", start="2026-10-20", end="2026-10-21")

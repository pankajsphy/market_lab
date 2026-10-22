import pandas as pd

from market_lab.portfolio import live_prices


def _closes(*values):
    return pd.DataFrame({"Close": list(values)},
                        index=pd.date_range("2026-10-20", periods=len(values), freq="D"))


def _refuse_nvda(ticker, **kwargs):
    if ticker == "NVDA":
        raise RuntimeError("request_history_kline failed: ... high frequency. Maximum 60 times per 30 seconds.")
    return _closes(100.0, 101.0)


def test_a_refused_ticker_is_a_missing_price_not_a_failed_portfolio(monkeypatch):
    """A rate-limit refusal on one symbol used to escape as a 500 for the whole
    Holdings table."""
    monkeypatch.setattr(live_prices, "get_ohlcv_with_timeout", _refuse_nvda)

    quotes = live_prices.fetch_last_and_prev_close(["AAPL", "NVDA"])

    assert quotes["AAPL"] == live_prices.LastAndPrevClose(last=101.0, prev_close=100.0)
    assert quotes["NVDA"] == live_prices.LastAndPrevClose(last=None, prev_close=None)


def test_a_refused_ticker_is_left_out_of_the_performance_history(monkeypatch):
    monkeypatch.setattr(live_prices, "get_ohlcv_with_timeout", _refuse_nvda)

    history = live_prices.fetch_price_history(["AAPL", "NVDA"], "2026-10-20", "2026-10-21")

    assert list(history) == ["AAPL"]

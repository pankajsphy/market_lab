import numpy as np
import pandas as pd

from market_lab.screener import pipeline as pipeline_module
from market_lab.screener.universe import UniverseTicker


def _fake_ohlcv(n=120, seed=0):
    rng = np.random.default_rng(seed)
    closes = 100.0 + np.cumsum(rng.normal(0.1, 0.4, n))
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    return pd.DataFrame(
        {
            "open": closes - 0.1,
            "high": closes + np.abs(rng.normal(0.3, 0.1, n)),
            "low": closes - np.abs(rng.normal(0.3, 0.1, n)),
            "close": closes,
            "volume": rng.integers(100_000, 500_000, n),
        },
        index=idx,
    )


def test_run_screener_end_to_end_with_mocked_data(monkeypatch):
    fake_universe = [
        UniverseTicker(ticker="AAA", market="NASDAQ"),
        UniverseTicker(ticker="BBB", market="NASDAQ"),
        UniverseTicker(ticker="CCC.AX", market="ASX"),
    ]
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)

    fundamentals_df = pd.DataFrame([
        dict(ticker="AAA", market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None),
        dict(ticker="BBB", market="NASDAQ", price=1.0, market_cap=1e7, float_shares=1e6,
             shares_outstanding=1e6, trailing_eps=-1.0, forward_eps=None, sector="Tech",
             avg_dollar_volume_30d=1e4, fetched_at="2026-01-01T00:00:00+00:00", error=None),
        dict(ticker="CCC.AX", market="ASX", price=20.0, market_cap=5e9, float_shares=1e8,
             shares_outstanding=1.1e8, trailing_eps=1.5, forward_eps=1.6, sector="Materials",
             avg_dollar_volume_30d=8e6, fetched_at="2026-01-01T00:00:00+00:00", error=None),
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)
    monkeypatch.setattr(pipeline_module, "get_ohlcv", lambda ticker, **kw: _fake_ohlcv(seed=hash(ticker) % 100))

    results = pipeline_module.run_screener(top_k=10)

    # BBB fails the fundamental filters (negative EPS, illiquid, penny price)
    # -- should never reach scoring at all.
    tickers_scored = {r.ticker for r in results}
    assert "BBB" not in tickers_scored
    assert tickers_scored == {"AAA", "CCC.AX"}
    # 110, not 100: divergence's 10 points sit on top of the original four
    # components rather than being carved out of them, so that scores already
    # stored in screener.db stay comparable with new ones.
    assert all(0.0 <= r.score.total <= 110.0 for r in results)
    # Ranked descending by score.
    assert [r.score.total for r in results] == sorted([r.score.total for r in results], reverse=True)


def test_run_screener_scores_bypass_filters_tickers_regardless_of_fundamentals(monkeypatch):
    fake_universe = [
        UniverseTicker(ticker="GOODCO", market="NASDAQ"),
        UniverseTicker(ticker="WATCHME.AX", market="ASX", bypass_filters=True),
    ]
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)

    fundamentals_df = pd.DataFrame([
        dict(ticker="GOODCO", market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None),
        # Fails every fundamental threshold (penny stock, negative EPS, illiquid,
        # tiny market cap/float) -- would normally be dropped by apply_filters.
        dict(ticker="WATCHME.AX", market="ASX", price=0.10, market_cap=1e6, float_shares=1e4,
             shares_outstanding=2e4, trailing_eps=-3.0, forward_eps=None, sector="Materials",
             avg_dollar_volume_30d=100.0, fetched_at="2026-01-01T00:00:00+00:00", error=None),
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)
    monkeypatch.setattr(pipeline_module, "get_ohlcv", lambda ticker, **kw: _fake_ohlcv(seed=hash(ticker) % 100))

    results = pipeline_module.run_screener(top_k=10)

    tickers_scored = {r.ticker for r in results}
    assert tickers_scored == {"GOODCO", "WATCHME.AX"}
    watchme = next(r for r in results if r.ticker == "WATCHME.AX")
    assert watchme.fundamentals_row.get("market_cap") == 1e6  # fundamentals still recorded for context


def test_run_screener_keeps_watchlist_tickers_beyond_top_k_cutoff(monkeypatch):
    # 5 strong NASDAQ candidates + 1 weak watchlist ticker. With top_k=5 the
    # watchlist ticker would normally be cut, but it must survive anyway.
    fake_universe = [UniverseTicker(ticker=f"N{i}", market="NASDAQ") for i in range(5)]
    fake_universe.append(UniverseTicker(ticker="WEAK.AX", market="ASX", bypass_filters=True))
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)

    fundamentals_df = pd.DataFrame([
        dict(ticker=f"N{i}", market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None)
        for i in range(5)
    ] + [
        dict(ticker="WEAK.AX", market="ASX", price=0.05, market_cap=1e5, float_shares=1e3,
             shares_outstanding=2e3, trailing_eps=-5.0, forward_eps=None, sector="Materials",
             avg_dollar_volume_30d=10.0, fetched_at="2026-01-01T00:00:00+00:00", error=None)
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)

    def fake_get_ohlcv(ticker, **kw):
        # Strong, steadily-rising series for the NASDAQ names; flat/weak for the watchlist ticker.
        # Deterministic per-ticker seed -- NOT hash(ticker), which Python randomizes per
        # process and would make this test's relative-score assertions flaky.
        seed = 0 if ticker == "WEAK.AX" else int(ticker[1]) + 1
        drift = 0.0 if ticker == "WEAK.AX" else 0.6
        n = 120
        rng = np.random.default_rng(seed)
        closes = 100.0 + np.cumsum(drift + rng.normal(0, 0.2, n))
        idx = pd.date_range("2025-01-01", periods=n, freq="D")
        return pd.DataFrame(
            {"open": closes - 0.1, "high": closes + 0.3, "low": closes - 0.3, "close": closes,
             "volume": rng.integers(100_000, 500_000, n)},
            index=idx,
        )

    monkeypatch.setattr(pipeline_module, "get_ohlcv", fake_get_ohlcv)

    results = pipeline_module.run_screener(top_k=5)

    assert len(results) == 6  # all 5 NASDAQ + the exempted watchlist straggler
    assert "WEAK.AX" in {r.ticker for r in results}
    weak = next(r for r in results if r.ticker == "WEAK.AX")
    assert weak.watchlist is True


def test_run_screener_respects_universe_limit(monkeypatch):
    fake_universe = [UniverseTicker(ticker=f"T{i}", market="NASDAQ") for i in range(5)]
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)

    fundamentals_df = pd.DataFrame([
        dict(ticker=f"T{i}", market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None)
        for i in range(5)
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)
    monkeypatch.setattr(pipeline_module, "get_ohlcv", lambda ticker, **kw: _fake_ohlcv(seed=hash(ticker) % 100))

    results = pipeline_module.run_screener(universe_limit=2, top_k=10)

    assert len(results) <= 2


def test_run_screener_drops_tickers_whose_ohlcv_fetch_fails(monkeypatch):
    fake_universe = [UniverseTicker(ticker="GOOD", market="NASDAQ"), UniverseTicker(ticker="BAD", market="NASDAQ")]
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)

    fundamentals_df = pd.DataFrame([
        dict(ticker=t, market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None)
        for t in ("GOOD", "BAD")
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)

    def fake_get_ohlcv(ticker, **kw):
        if ticker == "BAD":
            raise RuntimeError("simulated fetch failure")
        return _fake_ohlcv(seed=1)

    monkeypatch.setattr(pipeline_module, "get_ohlcv", fake_get_ohlcv)

    results = pipeline_module.run_screener(top_k=10)

    assert {r.ticker for r in results} == {"GOOD"}


def test_results_to_dataframe_shape(monkeypatch):
    fake_universe = [UniverseTicker(ticker="AAA", market="NASDAQ")]
    monkeypatch.setattr(pipeline_module, "load_universe", lambda config: fake_universe)
    fundamentals_df = pd.DataFrame([
        dict(ticker="AAA", market="NASDAQ", price=50.0, market_cap=1e9, float_shares=5e7,
             shares_outstanding=6e7, trailing_eps=2.0, forward_eps=2.2, sector="Tech",
             avg_dollar_volume_30d=5e6, fetched_at="2026-01-01T00:00:00+00:00", error=None)
    ])
    monkeypatch.setattr(pipeline_module, "fetch_many", lambda universe, **kw: fundamentals_df)
    monkeypatch.setattr(pipeline_module, "get_ohlcv", lambda ticker, **kw: _fake_ohlcv(seed=5))

    results = pipeline_module.run_screener(top_k=5)
    df = pipeline_module.results_to_dataframe(results)

    assert list(df.columns) == [
        "ticker", "market", "score", "trend_bias", "trend_points", "n_active_long_levels",
        "confluence_points", "profile_shape", "value_area_position", "value_area_points",
        "rsi", "rsi_points", "divergence", "divergence_points",
        "price", "market_cap", "sector", "watchlist",
    ]
    assert len(df) == len(results)

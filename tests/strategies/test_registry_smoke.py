"""Smoke tests for market_lab.strategies -- the first-ever test coverage for
the code merged in from finance/trading_strategies (Phase 4 consolidation).

Not a correctness suite for each strategy's trading logic (that would need
one dedicated test per strategy, out of scope for this migration) -- just
confirms every registry entry is constructible and that the generic
BacktestEngine/grid_search machinery runs end-to-end without hitting real
network calls (fetch_ohlcv is monkeypatched with synthetic OHLCV bars).
"""

import pandas as pd
import pytest

from market_lab.strategies import STRATEGY_REGISTRY, build_strategy
from market_lab.strategies.core.backtest import BacktestConfig, BacktestEngine
from market_lab.strategies.registry import SETUP_REGISTRY, list_all_trading_logic
from market_lab.strategies.generic.opening.opening_box import OpeningBoxConfig, OpeningBoxStrategy


def _synthetic_ohlcv(periods: int = 200, freq: str = "5min") -> pd.DataFrame:
    idx = pd.date_range("2026-06-01 09:30", periods=periods, freq=freq, tz="America/New_York")
    base = 100.0 + pd.Series(range(periods), index=idx) * 0.01
    return pd.DataFrame(
        {
            "Open": base,
            "High": base + 0.3,
            "Low": base - 0.3,
            "Close": base + 0.05,
            "Volume": [1000] * periods,
        },
        index=idx,
    )


@pytest.mark.parametrize("key", sorted(STRATEGY_REGISTRY.keys()))
def test_build_strategy_constructs_every_registered_strategy(key):
    strategy = build_strategy(key)
    assert strategy.config is not None


def test_list_all_trading_logic_covers_every_family():
    entries = list_all_trading_logic()
    families = {e["family"] for e in entries}
    keys_by_family = {f: {e["key"] for e in entries if e["family"] == f} for f in families}

    # "generic" is STRATEGY_REGISTRY; SETUP_REGISTRY spans two families --
    # the vp_playbook book setups and the "library" swing/intraday ones.
    assert families == {"generic", "vp_playbook", "library"}
    assert keys_by_family["generic"] == set(STRATEGY_REGISTRY.keys())
    assert keys_by_family["vp_playbook"] | keys_by_family["library"] == set(SETUP_REGISTRY.keys())


def test_every_setup_declares_known_horizons():
    from market_lab.horizons import HORIZONS

    for key, definition in SETUP_REGISTRY.items():
        assert definition.horizons, f"{key} declares no horizons"
        unknown = set(definition.horizons) - set(HORIZONS)
        assert not unknown, f"{key} declares unknown horizons: {unknown}"


@pytest.mark.parametrize("key", sorted(SETUP_REGISTRY.keys()))
def test_every_setup_is_callable_and_empty_on_no_data(key):
    df = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    atr = pd.Series(dtype=float)
    detect_fn = SETUP_REGISTRY[key].detect_fn
    assert detect_fn(df, atr) == []


def test_backtest_engine_runs_end_to_end(monkeypatch):
    import market_lab.strategies.core.backtest as backtest_module

    monkeypatch.setattr(backtest_module, "fetch_ohlcv", lambda *a, **k: _synthetic_ohlcv())

    config = BacktestConfig(symbols=["FAKE"], start_date="2026-06-01", end_date="2026-06-02", interval="5m")
    engine = BacktestEngine(config)
    result = engine.run(OpeningBoxStrategy(OpeningBoxConfig()))

    assert "FAKE" in result.symbol_metrics
    assert isinstance(result.trades, pd.DataFrame)


def test_grid_search_runs_end_to_end(monkeypatch):
    import market_lab.strategies.core.backtest as backtest_module

    monkeypatch.setattr(backtest_module, "fetch_ohlcv", lambda *a, **k: _synthetic_ohlcv())

    config = BacktestConfig(symbols=["FAKE"], start_date="2026-06-01", end_date="2026-06-02", interval="5m")
    engine = BacktestEngine(config)

    grid = engine.grid_search(
        strategy_class=OpeningBoxStrategy,
        base_config=OpeningBoxConfig(),
        param_grid={"take_profit_multiple": [1.0, 2.0], "wick_ratio_threshold": [0.4, 0.5]},
    )

    assert isinstance(grid, pd.DataFrame)
    assert len(grid) == 4  # full 2x2 sweep

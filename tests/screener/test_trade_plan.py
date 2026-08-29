import numpy as np
import pandas as pd

from market_lab.screener import trade_plan as trade_plan_module
from market_lab.screener.trade_plan import build_trade_plan
from market_lab.strategies.vp_playbook.setups.base import TradeLevel


def _trending_bars(n=150, drift=0.3, noise=0.3, start=100.0, seed=7):
    rng = np.random.default_rng(seed)
    closes = start + np.cumsum(drift + rng.normal(0, noise, n))
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    highs = closes + np.abs(rng.normal(0.3, 0.1, n))
    lows = closes - np.abs(rng.normal(0.3, 0.1, n))
    opens = closes - rng.normal(0, 0.1, n)
    volume = rng.integers(100_000, 500_000, n)
    return pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes, "volume": volume}, index=idx)


def _level(price, timestamp, setup_kind="volume_accumulation", confluences=None):
    return TradeLevel(
        timestamp=timestamp, price=price, direction="long", setup_kind=setup_kind,
        confluences=confluences or [],
    )


def test_build_trade_plan_empty_when_no_levels():
    df = _trending_bars()
    assert build_trade_plan(df, []) == []


def test_build_trade_plan_uses_volume_profile_when_available():
    df = _trending_bars()
    last_close = float(df["close"].iloc[-1])
    level = _level(last_close * 0.98, df.index[-5], confluences=["fair_value_gap"])

    plan = build_trade_plan(df, [level])

    assert len(plan) == 1
    row = plan[0]
    assert row.stop < row.entry < row.target
    assert row.risk_pct > 0
    assert row.reward_pct > 0
    assert row.risk_reward > 0
    assert row.confluences == ["fair_value_gap"]


def test_build_trade_plan_falls_back_to_atr_when_no_volume_profile(monkeypatch):
    monkeypatch.setattr(trade_plan_module, "compute_volume_profile", lambda df: None)
    df = _trending_bars()
    last_close = float(df["close"].iloc[-1])
    level = _level(last_close * 0.99, df.index[-3])

    plan = build_trade_plan(df, [level])

    assert len(plan) == 1
    row = plan[0]
    assert row.stop < row.entry < row.target


def test_build_trade_plan_drops_level_with_no_atr_and_no_profile(monkeypatch):
    monkeypatch.setattr(trade_plan_module, "compute_volume_profile", lambda df: None)
    n = 10
    idx = pd.date_range("2026-01-01", periods=n, freq="D")
    flat_df = pd.DataFrame(
        {"open": [100.0] * n, "high": [100.0] * n, "low": [100.0] * n, "close": [100.0] * n, "volume": [1000] * n},
        index=idx,
    )
    level = _level(100.0, idx[-1])

    plan = build_trade_plan(flat_df, [level])

    assert plan == []


def test_build_trade_plan_sorts_by_proximity_to_current_price():
    df = _trending_bars()
    last_close = float(df["close"].iloc[-1])
    near = _level(last_close * 0.99, df.index[-3], setup_kind="near")
    far = _level(last_close * 0.85, df.index[-10], setup_kind="far")

    plan = build_trade_plan(df, [far, near])

    assert [row.setup_kind for row in plan] == ["near", "far"]

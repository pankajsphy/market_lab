"""The swing profile: ATR, averages with slopes, the merged level ladder, gap
risk and beta, all from completed daily bars."""

import numpy as np
import pandas as pd
import pytest

from market_lab.core import swing_profile as sp


def _bars(n=300, seed=3, start=2.0, drift=0.0, vol=0.02, tz="Australia/Sydney"):
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, n)
    close = start * np.exp(np.cumsum(rets))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, vol / 3, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    idx = pd.date_range(end="2026-12-03", periods=n, freq="B", tz=tz)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close,
                         "volume": rng.integers(1e6, 5e6, n).astype(float)}, index=idx), rets


def test_profile_reports_the_last_session_and_its_volatility():
    df, _ = _bars()
    p = sp.profile(df)
    assert p["session"] == "2026-12-03"
    assert p["price"] == round(df["close"].iloc[-1], 2)
    assert 0 < p["atr"] < p["price"] and p["atr_pct"] == pytest.approx(p["atr"] / p["price"] * 100, abs=0.2)
    assert set(p["mas"]) == {"5", "20", "50", "100", "200"}
    assert all(m["slope"] in {"rising", "falling", "flat"} for m in p["mas"].values())
    assert 0 <= p["gap_share"] <= 1
    assert p["range_52w"]["low"] <= p["price"] <= p["range_52w"]["high"]


def test_ladder_sides_are_on_the_right_side_of_price_and_nearest_first():
    df, _ = _bars()
    p = sp.profile(df)
    above, below = p["ladder"]["above"], p["ladder"]["below"]
    assert above and below
    assert all(b["low"] > p["price"] for b in above) and all(b["high"] < p["price"] for b in below)
    assert [b["low"] for b in above] == sorted(b["low"] for b in above)
    assert [b["high"] for b in below] == sorted((b["high"] for b in below), reverse=True)
    assert len(above) <= sp.LADDER_EACH_SIDE and len(below) <= sp.LADDER_EACH_SIDE


def test_levels_within_a_third_of_an_atr_merge_into_one_band():
    out = sp.ladder([(2.50, "swing low 2 Nov"), (2.52, "swing low 30 Nov"), (2.43, "52-week low"),
                     (3.12, "swing high"), (3.14, "20-session high")], price=2.85, atr_value=0.17)
    below = out["below"]
    assert below[0]["low"] == 2.5 and below[0]["high"] == 2.52 and below[0]["families"] == 2
    assert below[1]["low"] == 2.43
    assert out["above"][0]["sources"] == ["swing high", "20-session high"]


def test_streak_counts_consecutive_closes():
    assert sp._streak(pd.Series([1, 2, 3, 4.0])) == 3
    assert sp._streak(pd.Series([4, 3, 3.5, 3.2, 3.0])) == -2
    assert sp._streak(pd.Series([1, 1.0])) == 0


def test_beta_recovers_a_known_multiple_of_the_market():
    market, rets = _bars(seed=5)
    stock = market.copy()
    stock["close"] = 3 * np.exp(np.cumsum(2 * rets))
    assert sp.beta(stock, market) == pytest.approx(2.0, abs=0.15)
    assert sp.beta(stock, None) is None


def test_beta_aligns_dates_across_time_zones():
    market, rets = _bars(seed=5, tz=None)
    stock, _ = _bars(seed=5)
    stock["close"] = market["close"].to_numpy()
    assert sp.beta(stock, market) == pytest.approx(1.0, abs=0.01)


def test_too_few_sessions_is_refused():
    df, _ = _bars(n=30)
    with pytest.raises(ValueError, match="needs"):
        sp.profile(df)


def test_lines_quote_prices_at_trading_precision():
    df, _ = _bars()
    text = "\n".join(sp.lines(sp.profile(df), market_name="the S&P/ASX 200"))
    assert "ATR(14)" in text and "level ladder" in text and "last close" in text
    assert "measured gap risk" in text
    p = sp.profile(df)
    assert f"{p['price']:.2f}" in text

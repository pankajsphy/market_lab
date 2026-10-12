"""Regimes, the path engine and stop-risk validation -- the review's defects pinned."""

import math

import numpy as np
import pandas as pd
import pytest

from market_lab.probabilities import regimes as rg
from market_lab.probabilities import squeeze_sim as ss
from market_lab.probabilities import stop_risk as sr


def random_bars(n=900, seed=0, vol=0.02, start="2022-01-03"):
    rng = np.random.default_rng(seed)
    r = rng.standard_normal(n) * vol * np.where(np.arange(n) % 300 < 100, 2.5, 1.0)   # volatility clusters
    close = 50 * np.exp(np.cumsum(r))
    open_ = close / np.exp(rng.standard_normal(n) * vol * 0.3)
    high = np.maximum(open_, close) * np.exp(np.abs(rng.standard_normal(n)) * vol * 0.5)
    low = np.minimum(open_, close) / np.exp(np.abs(rng.standard_normal(n)) * vol * 0.5)
    idx = pd.bdate_range(start, periods=n, tz="America/New_York")
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)


# -------------------------------------------------------------------- regimes


def test_regimes_do_not_change_when_the_future_arrives():
    bars = random_bars()
    early = rg.classify(bars["close"].iloc[:600])
    full = rg.classify(bars["close"])
    pd.testing.assert_series_equal(early, full.iloc[:600])


def test_direction_is_not_part_of_a_regime():
    bars = random_bars(seed=3)
    states = rg.classify(bars["close"])
    r = np.log(bars["close"]).diff()
    for k in range(3):
        x = r[states == k].dropna()
        assert (x > 0).any() and (x < 0).any()          # the original's "Squeeze" had no down days


def test_empty_rows_stay_empty_not_uniform():
    states = pd.Series([0, 0, 0, 1, 1, 0], dtype=float)
    p = rg.probabilities(rg.transition_counts(states))
    assert np.isnan(p[2]).all()                          # never observed: no invented 1/3s
    assert p[0].sum() == pytest.approx(1)


def test_pooled_counts_respect_until():
    tr = pd.DataFrame({"date": pd.to_datetime(["2024-01-02", "2024-06-03"]), "src": [0, 2], "dst": [1, 2],
                       "band": ["x", "x"]})
    assert pooled_ts(tr, "2024-03-01").sum() == 1


def pooled_ts(tr, until):
    return rg.pooled_counts(tr, until=until)["x"]


# --------------------------------------------------------------------- engine


def calm_only_model(sigma_daily=0.03, n=4000, seed=0):
    rng = np.random.default_rng(seed)
    days = np.column_stack([rng.standard_normal(n) * sigma_daily, np.zeros(n), np.zeros(n), np.zeros(n)])
    empty = np.empty((0, 4))
    cells = {(a, b): (days if (a, b) == (0, 0) else empty) for a in range(3) for b in range(3)}
    ages = {k: np.zeros(len(v)) for k, v in cells.items()}
    counts = np.zeros((3, 3)); counts[0, 0] = 10_000
    return ss.Model(counts=counts, prior=None, cells=cells, arrivals={0: days, 1: empty, 2: empty},
                    cell_ages=ages, arrival_ages={0: np.zeros(n), 1: np.zeros(0), 2: np.zeros(0)},
                    earnings=empty, state_sigma={0: sigma_daily, 1: sigma_daily, 2: sigma_daily}, today=0)


def test_units_daily_sigma_is_daily():
    """The original treated a daily sigma as annual: its paths moved ~19x too little."""
    m = calm_only_model(sigma_daily=0.03)
    sim = ss.simulate(m, sessions=5, paths=40_000, flags=ss.Flags(dirichlet=False, recency=False, earnings=False))
    cc = np.log(sim.close[0])
    assert cc.std() == pytest.approx(0.03, rel=0.05)
    # And the touch rate sits near the closed form at the same (annualised) sigma.
    # Daily closes are a discrete monitor, so it is somewhat below the continuous one.
    p_sim = float((sim.close >= 1.10).any(axis=0).mean())
    p_cf = sr.touch_closed_form(1.10, 0.03 * math.sqrt(252), 5)
    assert 0.5 * p_cf < p_sim <= p_cf * 1.05


def handmade(open_, high, low, close):
    a = lambda v: np.array(v, float)[:, None]
    return ss.Simulation(a(open_), a(high), a(low), a(close), np.zeros((len(open_), 1), int), "real", 1.0, [])


def test_gap_through_the_stop_fills_at_the_open():
    sim = handmade(open_=[1.00, 1.30], high=[1.05, 1.35], low=[0.98, 1.25], close=[1.02, 1.28])
    out = sr_pnl(sim)
    assert out["short_stop"] == pytest.approx(1 - 1.30)             # covered at the gap open, not 1.20


def test_stop_and_reverse_books_no_phantom_gap():
    # Triggers on day 1 (high 1.25 >= 1.20, opened below it -> fills at 1.20), then closes at 1.10.
    sim = handmade(open_=[1.10, 1.15], high=[1.25, 1.16], low=[1.05, 1.08], close=[1.18, 1.10])
    out = sr_pnl(sim)
    assert out["short_stop"] == pytest.approx(-0.20)
    assert out["stop_and_reverse"] == pytest.approx(-0.20 + (1.10 - 1.20))   # long from its real fill
    assert out["no_stop"] == pytest.approx(1 - 1.10)


def test_borrow_accrues_only_while_short():
    sim = handmade(open_=[1.0, 1.0, 1.25], high=[1.0, 1.0, 1.3], low=[1.0, 1.0, 1.2], close=[1.0, 1.0, 1.25])
    a = ss.strategies(sim, stop=1.2, borrow_bps=10)
    b = ss.strategies(sim, stop=1.2, borrow_bps=0)
    assert a["short_stop"]["pnl"]["mean"] - b["short_stop"]["pnl"]["mean"] == pytest.approx(-0.001 * 3)
    assert a["no_stop"]["pnl"]["mean"] - b["no_stop"]["pnl"]["mean"] == pytest.approx(-0.001 * 3)


def sr_pnl(sim):
    out = ss.strategies(sim, stop=1.20)
    return {k: out[k]["pnl"]["mean"] for k in ss.STRATEGIES}


def test_paths_start_in_todays_regime():
    m = calm_only_model()
    m.today = 0
    sim = ss.simulate(m, sessions=3, paths=100, flags=ss.Flags(dirichlet=False, recency=False))
    assert (sim.states[0] == 0).all()


def test_earnings_day_is_drawn_only_on_the_report_session():
    m = calm_only_model(sigma_daily=0.0001)
    m.earnings = np.tile([0.5, 0.0, 0.0, 0.0], (10, 1))          # every past reaction: +65% gap
    sim = ss.simulate(m, sessions=4, paths=500, earnings_step=3, flags=ss.Flags(dirichlet=False, recency=False))
    jumps = np.log(sim.open[2] / sim.close[1])
    assert np.allclose(jumps, 0.5) and np.abs(np.log(sim.open[1] / sim.close[0])).max() < 0.01


def test_dirichlet_with_large_counts_converges_to_the_point_matrix():
    m = calm_only_model()
    m.counts = np.array([[9000, 1000, 0], [0, 10000, 0], [0, 0, 10000]], float)
    mats = ss._matrices(m, ss.Flags(pooled_prior=False), 4000, np.random.default_rng(0))
    assert mats[:, 0, 1].mean() == pytest.approx(0.1, abs=0.005) and mats[:, 0, 1].std() < 0.01


def test_strategies_share_one_set_of_paths():
    m = calm_only_model()
    out = ss.strategies(ss.simulate(m, sessions=5, paths=2000), stop=1.05)
    assert out["short_stop"]["touch"] == out["stop_and_reverse"]["touch"] == out["touch"]


# ------------------------------------------------------------- validation


def test_closed_form_matches_known_values():
    assert sr.touch_closed_form(1.0, 0.3, 5) == 1.0
    assert sr.touch_closed_form(1.2, None, 5) is None
    # Far stop, low vol: essentially never.
    assert sr.touch_closed_form(1.5, 0.1, 5) < 1e-6
    # Monotone in sigma and in time.
    assert sr.touch_closed_form(1.1, 0.6, 5) > sr.touch_closed_form(1.1, 0.3, 5)
    assert sr.touch_closed_form(1.1, 0.6, 20) > sr.touch_closed_form(1.1, 0.6, 5)


def test_walk_forward_uses_only_data_up_to_each_date():
    bars = random_bars(n=700)
    full = sr.calibrate("X", bars, step=50, paths=200)
    cut = sr.calibrate("X", bars.iloc[:560], step=50, paths=200)
    shared = full[full["date"].isin(cut["date"])].set_index("date")
    cut = cut.set_index("date").loc[shared.index]
    cols = [c for c in cut.columns if c.startswith(("hist_", "cf_", "sim_"))]
    pd.testing.assert_frame_equal(shared[cols], cut[cols])


def test_score_brier_and_skill():
    preds = pd.DataFrame({"symbol": ["A", "A", "B", "B"], "outcome": [1, 0, 0, 0],
                          "hist_all": [0.25] * 4, "sim_full": [0.9, 0.1, 0.1, 0.1]})
    sc = sr.score(preds).set_index("method")
    assert sc.loc["hist_all", "brier"] == pytest.approx(0.1875)
    assert sc.loc["sim_full", "brier"] == pytest.approx((0.01 + 3 * 0.01) / 4)
    assert sc.loc["sim_full", "skill"] > 0
    assert sc.loc["sim_full", "delta"] < 0 and pd.isna(sc.loc["hist_all", "delta"])


def test_methods_are_ranked_on_a_common_sample():
    """A method that only exists on easy rows must not win for that alone."""
    rng = np.random.default_rng(0)
    n = 400
    easy = np.arange(n) < 100
    y = np.where(easy, 0, rng.random(n) < 0.3).astype(float)
    preds = pd.DataFrame({"symbol": np.repeat(list("ABCDEFGH"), n // 8), "outcome": y,
                          "hist_all": np.where(easy, 0.05, 0.3),
                          "cf_iv": np.where(easy, 0.0, np.nan)})          # only on the easy rows
    table = sr.score(preds, methods=["hist_all", "cf_iv"])
    assert table["n"].iloc[0] == 100                                     # scored where both exist
    scopes = sr.score_scopes(preds.assign(regime=0, earnings_in_window=False))
    assert "cf_iv" not in set(scopes["all"]["method"]) and "cf_iv" in set(scopes["with_iv"]["method"])


def test_beats_reference_needs_the_whole_interval_below_zero():
    assert sr.beats_reference({"delta_hi": -0.0001})
    assert not sr.beats_reference({"delta_hi": 0.0001})
    assert not sr.beats_reference({"delta_hi": None})


def test_pooled_prior_excludes_the_stock_itself_and_the_future():
    tr = pd.DataFrame({"symbol": ["A", "A", "B"], "band": ["x", "x", "x"],
                       "date": pd.to_datetime(["2024-01-02", "2024-05-01", "2024-01-03"]),
                       "src": [0, 0, 0], "dst": [1, 1, 2]})
    prior = sr.PooledPrior(tr)
    assert prior.counts("x", "2024-02-01").sum() == 2
    assert prior.counts("x", "2024-02-01", exclude="A").tolist()[0] == [0, 0, 1]
    assert prior.counts("x", "2024-12-01", exclude="B")[0, 1] == 2


def test_reading_is_cached_and_served_without_recomputing(tmp_path, monkeypatch):
    store = sr.StopRiskStore(tmp_path / "p.db")
    bars = random_bars(n=600)
    calls = []
    monkeypatch.setattr(sr, "daily_bars", lambda s: (calls.append(s), bars)[1])
    monkeypatch.setattr(sr, "earnings_reports", lambda s: pd.DataFrame(columns=["when"]))
    first = sr.reading("X", store=store)
    second = sr.reading("X", store=store)
    assert first["cached"] is False and second["cached"] is True and len(calls) == 1
    assert second["model"]["real"]["touch"] == first["model"]["real"]["touch"]


def test_brief_wording(tmp_path, monkeypatch):
    from market_lab.dashboard_api.claude_routes import describe_stop_risk

    store = sr.StopRiskStore(tmp_path / "p.db")
    monkeypatch.setattr(sr, "earnings_reports", lambda s: pd.DataFrame(columns=["when"]))
    r = sr.compute_reading("X", bars=random_bars(n=600), reports=pd.DataFrame(columns=["when"]), store=store, paths=2000)
    text = "\n".join(describe_stop_risk(r))
    assert "a +20% stop on a short within 5 sessions" in text
    assert "no walk-forward validation yet" in text and "stop-and-reverse P&L" in text


def test_verdict_is_json_safe_for_browsers(tmp_path):
    """The reference row has no delta; NaN would reach JSON.parse and break the page."""
    import json

    store = sr.StopRiskStore(tmp_path / "p.db")
    preds = pd.DataFrame({"symbol": ["A", "B"] * 50, "outcome": [0, 1] * 50, "hist_all": [0.5] * 100,
                          "sim_full": [0.4] * 100})
    store.save_calibration("2026-10-12", "all", sr.score(preds))
    v = sr._verdict(store, "calm", has_iv=False)
    json.dumps(v, allow_nan=False)

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from market_lab.forecasting.distribution.config import load, validate, horizons
from market_lab.forecasting.distribution.demo import synthetic_data
from market_lab.forecasting.distribution.features import build_features
from market_lab.forecasting.distribution.models import analog, markov
from market_lab.probabilities import regimes
from market_lab.forecasting.distribution.models.distribution import Distribution, mixture
from market_lab.forecasting.distribution.data.storage import validate_bars, save_json
from market_lab.forecasting.distribution.data.surface import summarize_surface
from market_lab.forecasting.distribution.data.moomoo_client import MoomooClient
from market_lab.data.moomoo_options import _paged
from market_lab.core.indicators import rsi, mfi


@pytest.fixture
def dataset():
    return synthetic_data(850)


def test_features_and_regimes_are_prefix_invariant(dataset):
    bars, options = dataset
    full = build_features(bars, options)
    prefix = build_features(bars.iloc[:600], options)
    pd.testing.assert_frame_equal(full.iloc[:600], prefix)
    assert prefix.regime.notna().sum() > 400


def test_historical_options_cannot_arrive_before_their_lag(dataset):
    bars, options = dataset
    before = build_features(bars, options)
    revised = options.copy()
    revised.loc[600:, "iv"] *= 10
    revised.loc[600:, "put_oi"] *= 20
    after = build_features(bars, revised)
    pd.testing.assert_series_equal(before.option_iv.iloc[:601], after.option_iv.iloc[:601])
    pd.testing.assert_series_equal(before.option_put_call_oi.iloc[:602], after.option_put_call_oi.iloc[:602])
    assert before.option_iv.iloc[601] != after.option_iv.iloc[601]


def test_snapshot_join_respects_timestamp_and_expires(dataset):
    bars, _ = dataset
    day = bars.index[600]
    # A snapshot collected at 17:00 must not appear in that day's 16:30 forecast.
    observed = (day + pd.Timedelta(hours=17)).tz_localize("America/New_York").tz_convert("UTC")
    surface = pd.DataFrame({"observed_at": [observed], "surface_atm_iv_30": [.3]})
    features = build_features(bars, surface=surface, max_age_days=4)
    assert np.isnan(features.surface_atm_iv_30.iloc[600])
    assert features.surface_atm_iv_30.iloc[601] == .3
    assert np.isnan(features.surface_atm_iv_30.iloc[610])


def test_discrete_probabilities_crps_and_fractional_shortfall():
    d = Distribution([-.2, 0, .1], [.1, .4, .5], high=[0,.1,.2], low=[-.3,0,0])
    s = d.summary(100, quantiles=[.05,.5,.9], thresholds=[0], intervals=[.8], confidence=.95)
    assert s["p_up"] + s["p_down"] + s["p_flat"] == pytest.approx(1)
    t = s["thresholds"][0]
    assert t["p_terminal_le"] + t["p_terminal_gt"] == pytest.approx(1)
    assert t["p_terminal_ge"] == pytest.approx(.9)
    assert s["risk"]["expected_shortfall_loss"] == pytest.approx(.2)
    brute = sum(w*abs(x-.02) for x,w in zip(d.values,d.weights)) - .5*sum(
        wx*wy*abs(x-y) for x,wx in zip(d.values,d.weights) for y,wy in zip(d.values,d.weights))
    assert d.crps(.02) == pytest.approx(brute)
    a = mixture(d,d,.3)
    assert a.probability(a.values>0) == pytest.approx(.5)


def test_analog_purges_unmatured_labels_and_uses_iv(dataset):
    bars, options = dataset
    features = build_features(bars, options)
    dist, info = analog.fit_predict(bars, features, 60, min_rows=100)
    assert info["last_training_label_end"] < str(bars.index[-1].date())
    assert "option_iv" in info["active_features"]
    assert dist.probability(dist.high >= .1) >= dist.probability(dist.values >= .1)
    assert dist.probability(dist.low <= -.1) >= dist.probability(dist.values <= -.1)


def test_markov_reproducible_normalized_and_preserves_extrema(dataset):
    bars, _ = dataset
    states = regimes.classify(bars.close)
    a, info = markov.simulate(bars, states, [1,5,20], paths=300, seed=8)
    b, _ = markov.simulate(bars, states, [1,5,20], paths=300, seed=8)
    np.testing.assert_allclose(info["transition_matrix"].sum(axis=1), 1)
    for h in a:
        np.testing.assert_array_equal(a[h].values, b[h].values)
        assert np.all(a[h].high >= a[h].values - 1e-12)
        assert np.all(a[h].low <= a[h].values + 1e-12)
        assert np.all(a[h].low > -1)
    assert np.all(a[20].high >= a[5].high)
    assert np.all(a[20].low <= a[5].low)


def test_flat_indicators_and_invalid_bars():
    bars = pd.DataFrame({"open":100.,"high":100.,"low":100.,"close":100.,"volume":1000.}, index=pd.bdate_range("2025-01-01",periods=40))
    assert rsi(bars.close).iloc[-1] == 50
    assert mfi(bars).iloc[-1] == 50
    with pytest.raises(ValueError, match="duplicate"):
        validate_bars(pd.concat([bars,bars]))
    bars.iloc[3, bars.columns.get_loc("high")] = 90
    with pytest.raises(ValueError, match="ordering"):
        validate_bars(bars)


def test_surface_interpolates_total_variance_in_decimal_units():
    rows = []
    for expiry, iv in (("2026-11-01",20.),("2026-11-21",40.)):
        for right, delta in (("CALL",.25),("PUT",-.25)):
            rows.append({"expiry":expiry,"option_type":right,"option_delta":delta,"option_strike_price":100.,
                         "bid_price":1.,"ask_price":1.1,"option_open_interest":50.,"option_implied_volatility":iv})
    out = summarize_surface(pd.DataFrame(rows),100.,"2026-10-12T20:00:00Z")
    assert out["surface_atm_iv_30"] == pytest.approx(np.sqrt((.2**2*20+.4**2*40)/2/30))
    assert np.isnan(out["surface_atm_iv_90"])


def test_history_pagination_and_context_cleanup(monkeypatch):
    monkeypatch.setattr("market_lab.forecasting.distribution.data.moomoo_client.limiter",lambda _:SimpleNamespace(acquire=lambda:None))
    rows = [{"time_key":f"2025-01-0{i}","open":100.,"high":101.,"low":99.,"close":100.,"volume":10.} for i in (2,3)]
    class Fake:
        closed = False
        def request_history_kline(self, **kw):
            index = 0 if kw["page_req_key"] is None else 1
            return 0, pd.DataFrame([rows[index]]), b"next" if index == 0 else None
        def close(self):
            self.closed = True
    ctx = Fake()
    sdk = SimpleNamespace(KLType=SimpleNamespace(K_DAY="K_DAY"),AuType=SimpleNamespace(QFQ="QFQ"))
    with MoomooClient(context_factory=lambda **_:ctx,sdk=sdk) as client:
        bars = client.get_historical_klines("US.AAPL",start="2025-01-01",end="2025-01-05")
        assert len(bars) == 2
    assert ctx.closed


def test_options_history_repeated_page_refuses_partial_data():
    def repeats(*args, **kwargs):
        return 0, pd.DataFrame({"iv":[25.]}), b"same"
    with pytest.raises(RuntimeError,match="repeated"):
        _paged(repeats,"US.AAPL","2020-01-01","2026-01-01")


def test_config_and_strict_json(tmp_path):
    cfg = load(Path(__file__).parents[3]/"config"/"forecasting.toml")
    cfg["forecast"]["horizons"] = [-1]
    with pytest.raises(ValueError,match="Horizons"):
        validate(cfg)
    assert horizons("1:5") == [1,2,3,4,5]
    save_json(tmp_path/"out.json", {"n":np.nan,"x":np.float64(.25)})
    assert 'NaN' not in (tmp_path/"out.json").read_text()


def test_backtest_uses_recent_matured_origins_for_each_horizon(dataset, monkeypatch):
    from market_lab.forecasting.distribution.backtest import evaluate
    bars, options = dataset
    cfg = load(Path(__file__).parents[3]/"config"/"forecasting.toml")
    cfg["forecast"]["horizons"] = [1,60]
    cfg["backtest"].update(initial_sessions=500, max_origins=2, step_sessions=20)
    seen = []
    def fake_forecast(prefix, config, **kwargs):
        seen.append((prefix.index[-1],len(prefix)))
        return {}, {h:Distribution([-.1,.1]) for h in config["forecast"]["horizons"]}
    monkeypatch.setattr("market_lab.forecasting.distribution.backtest.forecast", fake_forecast)
    summary, rows = evaluate(bars,cfg,code="SYNTHETIC",options=options)
    assert rows[rows.horizon_sessions == 1].origin.max() > rows[rows.horizon_sessions == 60].origin.max()
    assert all(row.label_end <= str(bars.index[-1].date()) for row in rows.itertuples())
    assert all(count == bars.index.get_loc(day)+1 for day,count in seen)
    assert all(score["origins"] == 2 for score in summary["scores"])
    assert all(sum(b["count"] for b in score["reliability_up"]) == 2 for score in summary["scores"])


def test_backtest_signature_changes_on_data_or_model_revision(dataset):
    from market_lab.forecasting.distribution.provenance import experiment_signature
    bars,options = dataset
    cfg = load(Path(__file__).parents[3]/"config"/"forecasting.toml")
    original = experiment_signature(bars,options,None,cfg)
    options.loc[100,"iv"] += 1
    assert original != experiment_signature(bars,options,None,cfg)
    revised = experiment_signature(bars,options,None,cfg)
    cfg["model"]["neighbors"] += 1
    assert revised != experiment_signature(bars,options,None,cfg)


def test_gateway_placeholder_normalization():
    from market_lab.data.moomoo_frames import numeric, records
    frame = pd.DataFrame({"iv":["N/A", "25.0", float("inf")]})
    assert records(numeric(frame,["iv"])) == [{"iv":None},{"iv":25.0},{"iv":None}]


def test_identities_hash_existing_sources_including_shared_modules():
    """Both code hashes read source files by path; a moved module must not break
    them (the dedupe into market_lab did, and no test caught it)."""
    import pandas as pd
    from market_lab.forecasting.distribution.model_store import ModelStore
    from market_lab.forecasting.distribution.provenance import experiment_signature

    bars = pd.DataFrame({"close": [1.0, 2.0]})
    for model in ("markov", "analog", "dtmc", "dtmc2", "hmm"):
        assert len(ModelStore.identity("US.X", model, bars, bars, {})) == 64
    cfg = load(Path(__file__).parents[3] / "config" / "forecasting.toml")
    assert len(experiment_signature(bars, None, None, cfg)) == 64

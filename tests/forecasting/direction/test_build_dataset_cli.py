"""CLI integration tests for a provenance-carrying daily dataset snapshot."""
import json

import numpy as np
import pandas as pd

from scripts.build_forecast_dataset import main
from market_lab.forecasting.direction.snapshots import load_snapshot


def _bars(n=90):
    dates = pd.bdate_range("2025-01-02", periods=n)
    close = 100 + np.arange(n) * 0.1 + np.sin(np.arange(n) / 4)
    return pd.DataFrame({"open": close - 0.1, "high": close + .4,
                         "low": close - .5, "close": close, "volume": 1000}, index=dates)


def test_csv_snapshot_is_saved_with_explicit_provenance(tmp_path, capsys):
    a = tmp_path / "a.csv"
    frame = _bars().reset_index(names="Date").rename(columns=str.capitalize)
    frame.to_csv(a, index=False)
    out = tmp_path / "snapshots"
    assert main(["--bars", f"AAA={a}", "--output-root", str(out),
                 "--adjustment-policy", "user_declared_adjusted",
                 "--universe-policy", "manual_current_survivors"]) == 0
    payload = json.loads(capsys.readouterr().out)
    snapshot, bars, manifest = load_snapshot(payload["snapshot_path"])
    assert len(snapshot.features) == 89
    assert len(bars["AAA"]) == 90
    assert manifest["source"] == "csv"
    assert manifest["adjustment_policy"] == "user_declared_adjusted"
    assert manifest["universe_policy"] == "manual_current_survivors"


def test_watchlist_snapshot_fetches_only_requested_market_and_limit(tmp_path, monkeypatch, capsys):
    from scripts import build_forecast_dataset as cli
    seen = []
    def fetch(symbol, **kw):
        seen.append(symbol)
        return _bars()
    monkeypatch.setattr(cli, "get_ohlcv_with_timeout", fetch)
    assert main(["--watchlist-market", "AU", "--limit", "2", "--output-root", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert seen == ["KCN.AX", "PLS.AX"]
    _, _, manifest = load_snapshot(payload["snapshot_path"])
    assert manifest["source"] == "market_lab_router"
    assert manifest["adjustment_policy"] == "yfinance_auto_adjust_true"
    assert manifest["universe_policy"] == "current_watchlist_survivors"

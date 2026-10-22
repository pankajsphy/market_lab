from __future__ import annotations

import json

import numpy as np
import pandas as pd

from scripts.train_direction_model import main


def _csv(path, offset):
    dates = pd.bdate_range("2025-01-02", periods=90)
    close = 100 + offset + np.arange(90) * 0.04 + np.sin(np.arange(90) * 0.6) * 2
    pd.DataFrame({"Date": dates, "Open": close - .1, "High": close + .7,
                  "Low": close - .8, "Close": close, "Volume": 1000}).to_csv(path, index=False)


def test_cli_trains_and_scores_without_publishing(tmp_path, capsys):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    _csv(a, 0)
    _csv(b, 30)
    db = tmp_path / "forecasts.db"
    assert main(["--bars", f"AAA={a}", "--bars", f"BBB={b}", "--db", str(db)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["forecasts"]) == 2
    assert payload["metrics"]["test_rows"] > 0
    assert payload["published"] is False
    assert not db.exists()


def test_cli_fetches_symbols_through_existing_router(monkeypatch, capsys, tmp_path):
    from scripts import train_direction_model as cli
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    _csv(a, 0)
    _csv(b, 30)
    seen = []
    def fetch(symbol, **kwargs):
        seen.append((symbol, kwargs["ktype"], kwargs["lookback_days"]))
        path = a if symbol == "AAA" else b
        return pd.read_csv(path, parse_dates=["Date"]).set_index("Date")
    monkeypatch.setattr(cli, "get_ohlcv_with_timeout", fetch)
    assert main(["--symbol", "AAA", "--symbol", "BBB", "--lookback-days", "365"]) == 0
    assert seen == [("AAA", "daily", 365), ("BBB", "daily", 365)]
    assert len(json.loads(capsys.readouterr().out)["forecasts"]) == 2


def test_cli_rejects_uncalibrated_publication_even_if_brier_improves(monkeypatch, tmp_path):
    from scripts import train_direction_model as cli
    original = cli.fit_daily_model
    def fit(*args, **kwargs):
        model = original(*args, **kwargs)
        model.metrics["model_brier_delta"] = 0.1
        return model
    monkeypatch.setattr(cli, "fit_daily_model", fit)
    monkeypatch.setattr(cli, "_eligible_for_publication", lambda forecast: True)
    a = tmp_path / "a.csv"
    _csv(a, 0)
    from pytest import raises
    with raises(ValueError, match="uncalibrated"):
        main(["--bars", f"AAA={a}", "--db", str(tmp_path / "blocked.db"), "--publish"])
    assert not (tmp_path / "blocked.db").exists()


def test_cli_rejects_publication_without_verified_final_bar_even_if_calibrated(monkeypatch, tmp_path):
    from scripts import train_direction_model as cli
    original = cli.fit_daily_model
    def fit(*args, **kwargs):
        model = original(*args, **kwargs)
        model.metrics["model_brier_delta"] = 0.1
        model.metrics["calibrated"] = True
        return model
    monkeypatch.setattr(cli, "fit_daily_model", fit)
    monkeypatch.setattr(cli, "_eligible_for_publication", lambda forecast: True)
    a = tmp_path / "a.csv"
    _csv(a, 0)
    from pytest import raises
    with raises(ValueError, match="final-bar provenance"):
        main(["--bars", f"AAA={a}", "--db", str(tmp_path / "blocked.db"), "--publish"])
    assert not (tmp_path / "blocked.db").exists()


def test_cli_rejects_historical_publication(tmp_path):
    a = tmp_path / "a.csv"
    _csv(a, 0)
    from pytest import raises
    with raises(ValueError, match="stale historical"):
        main(["--bars", f"AAA={a}", "--db", str(tmp_path / "forbidden.db"), "--publish"])

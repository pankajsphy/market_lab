"""End-to-end CLI replay of a frozen daily forecast snapshot."""
import json

import numpy as np
import pandas as pd

from market_lab.forecasting.direction.dataset import build_daily_dataset
from market_lab.forecasting.direction.snapshots import save_snapshot
from scripts.evaluate_direction_model import main


def _bars(n=260, offset=0):
    idx = pd.bdate_range("2024-01-02", periods=n)
    close = 100 + offset + np.arange(n) * .03 + np.sin(np.arange(n) * .53) * 1.8
    return pd.DataFrame({"open": close - .1, "high": close + .6,
                         "low": close - .7, "close": close,
                         "volume": 1000 + np.arange(n) % 11 * 17}, index=idx)


def test_evaluation_cli_rejects_overlapping_validation_windows(tmp_path):
    import pytest
    frames = {"AAA": _bars(), "BBB": _bars(offset=30)}
    location = save_snapshot(frames, build_daily_dataset(frames), tmp_path / "snapshots",
                             source="fixture", adjustment_policy="synthetic_adjusted",
                             universe_policy="test_fixture")
    report = tmp_path / "overlap.json"
    with pytest.raises(ValueError, match="overlap"):
        main(["--snapshot", str(location), "--report", str(report),
              "--min-train-dates", "80", "--validation-dates", "30", "--step-dates", "15"])
    assert not report.exists()


def test_evaluation_cli_requires_single_market(tmp_path):
    import pytest
    frames = {"AAA": _bars(), "BHP.AX": _bars(offset=30)}
    location = save_snapshot(frames, build_daily_dataset(frames), tmp_path / "snapshots",
                             source="fixture", adjustment_policy="synthetic_adjusted",
                             universe_policy="test_fixture")
    with pytest.raises(ValueError, match="single market"):
        main(["--snapshot", str(location), "--report", str(tmp_path / "mixed.json"),
              "--min-train-dates", "80"])


def test_evaluation_cli_does_not_leave_report_when_predictions_fail(tmp_path, monkeypatch):
    import pytest
    frames = {"AAA": _bars(), "BBB": _bars(offset=30)}
    location = save_snapshot(frames, build_daily_dataset(frames), tmp_path / "snapshots",
                             source="fixture", adjustment_policy="synthetic_adjusted",
                             universe_policy="test_fixture")
    report = tmp_path / "failed.json"
    def fail(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(pd.DataFrame, "to_parquet", fail)
    with pytest.raises(OSError, match="disk full"):
        main(["--snapshot", str(location), "--report", str(report),
              "--min-train-dates", "80", "--validation-dates", "30"])
    assert not report.exists()
    assert not report.with_suffix(".predictions.parquet").exists()


def test_evaluation_cli_replays_snapshot_without_scoring_holdout(tmp_path, capsys):
    frames = {"AAA": _bars(), "BBB": _bars(offset=30)}
    location = save_snapshot(frames, build_daily_dataset(frames), tmp_path / "snapshots",
                             source="fixture", adjustment_policy="synthetic_adjusted",
                             universe_policy="test_fixture")
    report = tmp_path / "evaluation.json"
    assert main(["--snapshot", str(location), "--min-train-dates", "80",
                 "--validation-dates", "30", "--step-dates", "30",
                 "--report", str(report)]) == 0
    result = json.loads(report.read_text())
    assert result["holdout_start"]
    assert len(result["folds"]) >= 2
    assert result["aggregate"]["validation_rows"] > 0
    assert result["aggregate"]["baseline_brier"] >= 0
    assert len(result["aggregate"]["model_brier_delta_ci95"]) == 2
    assert "final_holdout_brier" not in result
    assert json.loads(capsys.readouterr().out)["report_path"] == str(report)

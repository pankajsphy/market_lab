"""Immutable, auditable on-disk daily forecast snapshots."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest

from market_lab.forecasting.direction.dataset import DailyDataset, build_daily_dataset
from market_lab.forecasting.direction.snapshots import load_snapshot, save_snapshot
import market_lab.forecasting.direction.snapshots as snapshots


def _bars(offset: float = 0) -> pd.DataFrame:
    dates = pd.bdate_range("2025-01-02", periods=36)
    close = 100 + offset + np.arange(len(dates)) * .2
    return pd.DataFrame({
        "open": close - .1, "high": close + .5, "low": close - .7,
        "close": close, "volume": 1000 + np.arange(len(dates)),
    }, index=dates)


def _save(tmp_path, frames=None, dataset=None, **policies):
    frames = frames if frames is not None else {"AAA": _bars(), "BBB": _bars(10)}
    dataset = dataset if dataset is not None else build_daily_dataset(frames)
    return save_snapshot(frames, dataset, tmp_path, source="fixture-vendor",
                         adjustment_policy="raw-unadjusted", universe_policy="fixed-AAA-BBB",
                         **policies)


def test_roundtrip_preserves_raw_bars_features_labels_and_manifest(tmp_path):
    frames = {"AAA": _bars(), "BBB": _bars(10)}
    dataset = build_daily_dataset(frames)
    path = _save(tmp_path, frames, dataset)
    restored, raw, manifest = load_snapshot(path)
    for symbol in frames:
        pdt.assert_frame_equal(raw[symbol], frames[symbol], check_freq=False)
    pdt.assert_frame_equal(restored.features, dataset.features)
    pdt.assert_frame_equal(restored.labels, dataset.labels)
    assert not set(dataset.labels.columns).intersection(restored.features.columns)
    assert manifest["schema_version"] == 1
    assert manifest["created_at"].endswith("Z")
    assert manifest["source"] == "fixture-vendor"
    assert manifest["adjustment_policy"] == "raw-unadjusted"
    assert manifest["universe_policy"] == "fixed-AAA-BBB"
    assert manifest["coverage"]["symbols"] == ["AAA", "BBB"]
    assert manifest["coverage"]["bar_count"] == 72
    assert manifest["coverage"]["row_count"] == len(dataset.features)
    assert manifest["coverage"]["first_date"] == "2025-01-02"
    assert manifest["coverage"]["last_date"] == str(frames["AAA"].index[-1].date())
    assert set(manifest["files"]) == {"bars/AAA.parquet", "bars/BBB.parquet", "features.parquet", "labels.parquet"}
    for name, digest in manifest["files"].items():
        assert digest == hashlib.sha256((path / name).read_bytes()).hexdigest()
    assert json.loads((path / "manifest.json").read_text()) == manifest


def test_rejects_flipped_outcomes_even_if_dates_and_target_prices_match(tmp_path):
    frames = {"AAA": _bars()}
    dataset = build_daily_dataset(frames)
    wrong = dataset.labels.copy()
    wrong["up"] = ~wrong["up"]
    with pytest.raises(ValueError, match="feature|label|recompute"):
        _save(tmp_path, frames, DailyDataset(dataset.features, wrong))
    assert not list(tmp_path.iterdir())


def test_rejects_future_derived_feature_with_valid_label_frame(tmp_path):
    frames = {"AAA": _bars()}
    dataset = build_daily_dataset(frames)
    wrong = dataset.features.copy()
    wrong["ret_1"] = dataset.labels["up"].astype(float)
    with pytest.raises(ValueError, match="feature|recompute"):
        _save(tmp_path, frames, DailyDataset(wrong, dataset.labels))
    assert not list(tmp_path.iterdir())


def test_rejects_target_leak_even_when_label_frame_omits_that_column(tmp_path):
    frames = {"AAA": _bars()}
    dataset = build_daily_dataset(frames)
    features = dataset.features.assign(target_close=dataset.labels["target_close"])
    labels = dataset.labels.drop(columns="target_close")
    with pytest.raises(ValueError, match="target"):
        _save(tmp_path, frames, DailyDataset(features, labels))
    assert not list(tmp_path.iterdir())


def test_rejects_swapped_labels_that_no_longer_match_bars(tmp_path):
    frames = {"AAA": _bars()}
    dataset = build_daily_dataset(frames)
    wrong = dataset.labels.iloc[::-1].reset_index(drop=True)
    with pytest.raises(ValueError, match="label|align|match"):
        _save(tmp_path, frames, DailyDataset(dataset.features, wrong))
    assert not list(tmp_path.iterdir())


def test_tampered_parquet_fails_closed(tmp_path):
    path = _save(tmp_path)
    payload = path / "bars" / "AAA.parquet"
    payload.write_bytes(payload.read_bytes() + b"tampered")
    with pytest.raises(ValueError, match="checksum"):
        load_snapshot(path)


def test_unsupported_schema_fails_closed(tmp_path):
    path = _save(tmp_path)
    manifest_path = path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["schema_version"] = 2
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="schema"):
        load_snapshot(path)


def test_manifest_metadata_tampering_fails_closed(tmp_path):
    path = _save(tmp_path)
    manifest_path = path / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["source"] = "different vendor"
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="manifest|integrity"):
        load_snapshot(path)


def test_repeated_writes_make_distinct_immutable_versions(tmp_path, monkeypatch):
    first = _save(tmp_path)
    first_manifest = (first / "manifest.json").read_bytes()
    second = _save(tmp_path)
    assert first != second
    assert (first / "manifest.json").read_bytes() == first_manifest
    assert load_snapshot(second)[2]["schema_version"] == 1

    # Reproduce the first ID and timestamp: publishing must refuse its directory.
    original_time = snapshots.datetime.fromisoformat(json.loads(first_manifest)["created_at"].replace("Z", "+00:00"))
    class FixedDatetime(snapshots.datetime):
        @classmethod
        def now(cls, tz=None):
            return original_time
    monkeypatch.setattr(snapshots, "datetime", FixedDatetime)
    monkeypatch.setattr(snapshots, "uuid4", lambda: type("Id", (), {"hex": first.name.rsplit("-", 2)[-2]})())
    with pytest.raises(FileExistsError):
        _save(tmp_path)
    assert (first / "manifest.json").read_bytes() == first_manifest


@pytest.mark.parametrize("bad", ["", "   ", "vendor\nsecret"])
def test_bad_metadata_is_rejected_before_writing(tmp_path, bad):
    frames = {"AAA": _bars()}
    with pytest.raises(ValueError, match="source"):
        save_snapshot(frames, build_daily_dataset(frames), tmp_path, source=bad,
                      adjustment_policy="raw", universe_policy="fixed")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("index_change", ["duplicate", "reverse"])
def test_duplicate_or_unsorted_bars_are_rejected(tmp_path, index_change):
    bars = _bars()
    dataset = build_daily_dataset({"AAA": bars})
    bad_bars = bars.copy()
    if index_change == "duplicate":
        dates = bad_bars.index.to_list()
        dates[1] = dates[0]
        bad_bars.index = pd.DatetimeIndex(dates)
    else:
        bad_bars = bad_bars.iloc[::-1]
    with pytest.raises(ValueError, match="unique ascending"):
        _save(tmp_path, {"AAA": bad_bars}, dataset)
    assert not list(tmp_path.iterdir())


def test_local_timezone_bars_roundtrip_without_changing_session_dates(tmp_path):
    bars = _bars()
    bars.index = bars.index.tz_localize("Australia/Sydney")
    path = _save(tmp_path, {"AU.BHP": bars}, build_daily_dataset({"AU.BHP": bars}))
    restored, raw, _ = load_snapshot(path)
    pdt.assert_frame_equal(raw["AU.BHP"], bars, check_freq=False)
    assert restored.features["as_of"].iloc[0] == pd.Timestamp("2025-01-02")


def test_one_ulp_library_drift_does_not_reject_a_valid_snapshot(tmp_path, monkeypatch):
    """A recompute that differs by floating-point noise is the same dataset."""
    path = _save(tmp_path)
    real = snapshots.build_daily_dataset

    def drifted(frames):
        ds = real(frames)
        f = ds.features.copy()
        floats = f.select_dtypes("float").columns
        f[floats] = np.nextafter(f[floats].to_numpy(), np.inf)
        return DailyDataset(f, ds.labels)

    monkeypatch.setattr(snapshots, "build_daily_dataset", drifted)
    load_snapshot(path)                                   # used to raise "do not recompute"


def test_a_real_difference_is_still_rejected(tmp_path, monkeypatch):
    path = _save(tmp_path)
    real = snapshots.build_daily_dataset

    def altered(frames):
        ds = real(frames)
        f = ds.features.copy()
        col = f.select_dtypes("float").columns[0]
        f[col] = f[col] * 1.001
        return DailyDataset(f, ds.labels)

    monkeypatch.setattr(snapshots, "build_daily_dataset", altered)
    with pytest.raises(ValueError, match="do not recompute"):
        load_snapshot(path)

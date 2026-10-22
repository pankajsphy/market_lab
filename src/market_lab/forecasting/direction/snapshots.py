"""Versioned, self-contained daily dataset snapshots without external data access."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4

import pandas as pd

from .dataset import DailyDataset, build_daily_dataset

SCHEMA_VERSION = 1
_SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _coverage(frames: dict[str, pd.DataFrame], dataset: DailyDataset) -> dict:
    dates = [pd.Timestamp(date).date() for frame in frames.values() for date in frame.index]
    return {
        "symbols": sorted(frames),
        "first_date": min(dates).isoformat(),
        "last_date": max(dates).isoformat(),
        "bar_count": sum(len(frame) for frame in frames.values()),
        "row_count": len(dataset.features),
        "bars_by_symbol": {
            symbol: {
                "first_date": pd.Timestamp(frame.index[0]).date().isoformat(),
                "last_date": pd.Timestamp(frame.index[-1]).date().isoformat(),
                "count": len(frame),
            }
            for symbol, frame in sorted(frames.items())
        },
    }


def _validate(frames: dict[str, pd.DataFrame], dataset: DailyDataset) -> None:
    if not frames:
        raise ValueError("snapshot needs nonempty bars")
    for symbol, frame in frames.items():
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol) or symbol in {".", ".."}:
            raise ValueError(f"invalid symbol: {symbol!r}")
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            raise ValueError(f"{symbol}: bars must be nonempty")
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.hasnans:
            raise ValueError(f"{symbol}: bars need valid dates")
        if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
            raise ValueError(f"{symbol}: bars must have unique ascending dates")
    if not isinstance(dataset, DailyDataset):
        raise ValueError("dataset must be DailyDataset")
    features, labels = dataset.features, dataset.labels
    if features.empty or len(features) != len(labels) or not features.index.equals(labels.index):
        raise ValueError("features and labels must have aligned rows")
    target_columns = {"target_date", "target_close", "next_return", "up"}
    if set(features.columns) & (set(labels.columns) | target_columns):
        raise ValueError("target columns must not enter features")
    if not {"symbol", "as_of"}.issubset(features.columns):
        raise ValueError("features must include symbol and as_of")
    if features.duplicated(["symbol", "as_of"]).any():
        raise ValueError("duplicate dataset rows")
    if not features.sort_values(["as_of", "symbol"]).index.equals(features.index):
        raise ValueError("dataset rows must be sorted by as_of and symbol")
    if set(features["symbol"]) - {s.upper() for s in frames}:
        raise ValueError("dataset contains symbols absent from bars")
    if not {"target_date", "target_close"}.issubset(labels.columns):
        raise ValueError("labels must include target_date and target_close")
    for symbol, frame in frames.items():
        mask = features["symbol"] == symbol.upper()
        bar_dates = frame.index.tz_localize(None) if frame.index.tz is not None else frame.index
        positions = bar_dates.get_indexer(pd.DatetimeIndex(features.loc[mask, "as_of"]))
        if (positions < 0).any() or (positions >= len(frame) - 1).any():
            raise ValueError(f"{symbol}: feature dates do not align with bars")
        target_dates = pd.DatetimeIndex(labels.loc[mask, "target_date"])
        if not target_dates.equals(bar_dates[positions + 1]):
            raise ValueError(f"{symbol}: label target dates do not match next bars")
        if not (labels.loc[mask, "target_close"].to_numpy() == frame["close"].iloc[positions + 1].to_numpy()).all():
            raise ValueError(f"{symbol}: label closes do not match bars")
    # A checksum alone cannot distinguish a valid snapshot from a dataset
    # contaminated *before* it was saved. Recompute from the archived bars:
    # this catches flipped outcomes, altered returns and any future-derived
    # feature masquerading as a valid numeric column. Strict schema equality
    # also prevents silently adding an unreviewed feature to v1.
    #
    # Floats are compared to a relative 1e-9, not bit-exactly: a snapshot is
    # meant to outlive library upgrades, and a pandas/numpy/BLAS change that
    # moves a rolling mean by one ULP would otherwise fail a valid archive as
    # "contaminated". Contamination -- a flipped label, a future-derived
    # column -- is many orders of magnitude larger. Non-float columns stay exact.
    expected = build_daily_dataset(frames)
    try:
        pd.testing.assert_frame_equal(features, expected.features, check_exact=False, rtol=1e-9, atol=1e-12)
    except AssertionError as exc:
        raise ValueError("snapshot features do not recompute from raw bars") from exc
    try:
        pd.testing.assert_frame_equal(labels, expected.labels, check_exact=False, rtol=1e-9, atol=1e-12)
    except AssertionError as exc:
        raise ValueError("snapshot labels do not recompute from raw bars") from exc


def save_snapshot(
    frames: dict[str, pd.DataFrame], dataset: DailyDataset, root: str | Path,
    *, source: str, adjustment_policy: str, universe_policy: str,
) -> Path:
    """Atomically publish a new, never-reused v1 directory under *root*."""
    for field, value in {"source": source, "adjustment_policy": adjustment_policy,
                         "universe_policy": universe_policy}.items():
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError(f"{field} must be nonempty text without control characters")
    _validate(frames, dataset)
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    version_prefix = f"v{SCHEMA_VERSION}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex}"
    staging = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=root))
    try:
        (staging / "bars").mkdir()
        files: dict[str, str] = {}
        for symbol, frame in sorted(frames.items()):
            name = f"bars/{symbol}.parquet"
            frame.to_parquet(staging / name)
            files[name] = _sha256(staging / name)
        for name, frame in (("features.parquet", dataset.features), ("labels.parquet", dataset.labels)):
            frame.to_parquet(staging / name)
            files[name] = _sha256(staging / name)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "created_at": created_at,
            "source": source,
            "adjustment_policy": adjustment_policy,
            "universe_policy": universe_policy,
            "coverage": _coverage(frames, dataset),
            "files": files,
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        destination = root / f"{version_prefix}-{_sha256(staging / 'manifest.json')}"
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        os.rename(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return destination


def load_snapshot(path: str | Path) -> tuple[DailyDataset, dict[str, pd.DataFrame], dict]:
    """Reject modified, malformed, or unsupported snapshots before reading parquet."""
    path = Path(path)
    manifest_path = path / "manifest.json"
    if manifest_path.is_symlink():
        raise ValueError("snapshot manifest is a symlink")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid snapshot manifest") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION or isinstance(manifest.get("schema_version"), bool):
        raise ValueError("unsupported snapshot schema version")
    if not path.name.endswith(f"-{_sha256(manifest_path)}"):
        raise ValueError("snapshot manifest integrity mismatch")
    if set(manifest) != {"schema_version", "created_at", "source", "adjustment_policy", "universe_policy", "coverage", "files"}:
        raise ValueError("invalid snapshot manifest fields")
    try:
        created = datetime.fromisoformat(manifest["created_at"].replace("Z", "+00:00"))
        if created.tzinfo is None or not manifest["created_at"].endswith("Z"):
            raise ValueError("created_at must be UTC")
        for field in ("source", "adjustment_policy", "universe_policy"):
            if not isinstance(manifest[field], str) or not manifest[field].strip() or any(ord(c) < 32 for c in manifest[field]):
                raise ValueError(f"invalid {field}")
        coverage = manifest["coverage"]
        symbols = coverage["symbols"]
        if not isinstance(symbols, list) or not symbols or symbols != sorted(set(symbols)) or not all(isinstance(s, str) and _SYMBOL.fullmatch(s) and s not in {".", ".."} for s in symbols):
            raise ValueError("invalid snapshot symbols")
        expected = {"features.parquet", "labels.parquet", *(f"bars/{s}.parquet" for s in symbols)}
        files = manifest["files"]
        if not isinstance(files, dict) or set(files) != expected:
            raise ValueError("invalid snapshot files")
        if set(coverage) != {"symbols", "first_date", "last_date", "bar_count", "row_count", "bars_by_symbol"}:
            raise ValueError("invalid snapshot coverage")
        for name, digest in files.items():
            target = path / name
            if not isinstance(digest, str) or not _DIGEST.fullmatch(digest) or target.is_symlink() or not target.is_file() or _sha256(target) != digest:
                raise ValueError(f"snapshot checksum mismatch: {name}")
        # Reject unlisted payloads, which otherwise could silently alter a snapshot.
        actual = {str(p.relative_to(path)) for p in path.rglob("*") if p.is_file() or p.is_symlink()}
        if actual != expected | {"manifest.json"}:
            raise ValueError("unexpected snapshot files")
        frames = {symbol: pd.read_parquet(path / f"bars/{symbol}.parquet") for symbol in symbols}
        dataset = DailyDataset(pd.read_parquet(path / "features.parquet"), pd.read_parquet(path / "labels.parquet"))
        _validate(frames, dataset)
        if _coverage(frames, dataset) != coverage:
            raise ValueError("snapshot coverage mismatch")
    except (KeyError, TypeError, AttributeError, OSError) as exc:
        raise ValueError("invalid snapshot data") from exc
    return dataset, frames, manifest

"""Replay a frozen daily snapshot through date-grouped walk-forward folds.

Example:
  uv run python scripts/evaluate_direction_model.py --snapshot scripts/outputs/forecast_datasets/<id> --report scripts/outputs/forecast_eval.json

The final holdout is RESERVED, never read for metric selection here. This
command produces research measurements, never an issued forecast.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from sklearn.metrics import brier_score_loss

from market_lab.data.router import market_of
from market_lab.forecasting.direction.evaluate import walk_forward_evaluate
from market_lab.forecasting.direction.snapshots import load_snapshot
from market_lab.forecasting.direction.uncertainty import date_block_brier_delta_ci


def _brier(y, p) -> float:
    return float(brier_score_loss(y.astype(int), p.astype(float)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--min-train-dates", type=int, default=120)
    parser.add_argument("--validation-dates", type=int, default=30)
    parser.add_argument("--step-dates", type=int, default=30)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    args = parser.parse_args(argv)
    if args.step_dates < args.validation_dates:
        raise ValueError("overlapping validation windows double-count predictions; step-dates must be >= validation-dates")
    dataset, _, manifest = load_snapshot(args.snapshot)
    markets = {market_of(symbol) for symbol in dataset.features["symbol"].unique()}
    if len(markets) != 1:
        raise ValueError("evaluate a single market per snapshot/report; do not pool market sessions")
    result = walk_forward_evaluate(dataset, min_train_dates=args.min_train_dates,
                                   validation_dates=args.validation_dates,
                                   step_dates=args.step_dates,
                                   holdout_fraction=args.holdout_fraction)
    predictions = result.predictions
    if predictions.empty:
        raise ValueError("no walk-forward predictions")
    y = predictions["outcome_up"]
    aggregate = {
        "validation_rows": int(len(predictions)),
        "model_brier": _brier(y, predictions["p_up"]),
        "baseline_brier": _brier(y, predictions["baseline_p_up"]),
        "previous_sign_brier": _brier(y, predictions["previous_sign_p_up"]),
        "model_brier_delta": _brier(y, predictions["baseline_p_up"]) - _brier(y, predictions["p_up"]),
        "model_brier_delta_ci95": list(date_block_brier_delta_ci(predictions)),
        "ci_method": "5-session moving-block bootstrap over dates, 1000 draws, seed 42; positive delta favors model",
        "symbols": int(predictions["symbol"].nunique()),
        "validation_dates": int(predictions["as_of"].nunique()),
    }
    fold_summaries = result.folds.to_dict(orient="records")
    report = {
        "snapshot_path": str(args.snapshot),
        "source": manifest["source"],
        "adjustment_policy": manifest["adjustment_policy"],
        "universe_policy": manifest["universe_policy"],
        "holdout_start": result.holdout_start.isoformat(),
        "folds": fold_summaries,
        "aggregate": aggregate,
        "release_status": "research_only_no_publication",
    }
    prediction_path = args.report.with_suffix(".predictions.parquet")
    if args.report.exists() or prediction_path.exists():
        raise FileExistsError(f"immutable evaluation report already exists: {args.report}")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    # Stage both outputs on the destination filesystem, then hard-link into
    # place without overwriting prior research. A failed Parquet write leaves
    # no final JSON that could be mistaken for a complete evaluation.
    with tempfile.TemporaryDirectory(prefix=".forecast-report-", dir=args.report.parent) as tmp:
        staged_report = Path(tmp) / "report.json"
        staged_predictions = Path(tmp) / "predictions.parquet"
        predictions.to_parquet(staged_predictions, index=False)
        staged_report.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        os.link(staged_predictions, prediction_path)
        try:
            os.link(staged_report, args.report)
        except Exception:
            prediction_path.unlink(missing_ok=True)
            raise
    print(json.dumps({"report_path": str(args.report), "predictions_path": str(prediction_path),
                      "fold_count": len(report["folds"]), "aggregate": aggregate}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Entry point for market_lab's existing task scheduler.

Runs in a child process so stopping or timing out a long evaluation does
not leave an orphan computation. Results are prepared separately and each
file is replaced only after all requested models for a ticker succeed.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil

from . import cli, config
from .data.storage import load_dataset, save_json
from .provenance import experiment_signature


def _current(out, stem, signature, mode):
    try:
        if not (out / f"{stem}_forecast.html").is_file():
            return False
        if json.loads((out / f"{stem}_forecast.json").read_text())["experiment_signature"] != signature:
            return False
        if mode == "evaluate":
            evaluation = json.loads((out / f"{stem}_backtest.json").read_text())
            return (evaluation["experiment_signature"] == signature and
                    evaluation["rows_sha256"] == hashlib.sha256((out / f"{stem}_backtest.csv").read_bytes()).hexdigest())
        return True
    except (OSError, ValueError, KeyError):
        return False


def execute(request_file):
    request_file = Path(request_file).resolve()
    work = request_file.parent
    request = json.loads(request_file.read_text())
    cfg = config.load()
    if request.get("report_directory"):
        cfg["report"]["directory"] = Path(request["report_directory"]).expanduser().resolve()
    destination = cfg["report"]["directory"]
    destination.mkdir(parents=True, exist_ok=True)
    dry = bool(request["dry_run"])
    mode = request["mode"]
    if mode not in {"refresh", "evaluate"}:
        raise ValueError("Unknown scheduled forecast mode.")
    models = list(dict.fromkeys(request["models"]))
    if len(models) < 2 or not set(models) <= {"ensemble", "markov", "dtmc", "dtmc2", "hmm"}:
        raise ValueError("Select at least two supported probability models.")
    codes = [config.symbol(code) for code in request["symbols"]]
    completed, skipped, failures = [], [], []
    lock_path = cfg["root"] / "work" / "scheduled_runs" / "models.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another scheduled forecast job is still running.") from exc
        for code in codes:
            try:
                if request["collect_data"]:
                    from .data.moomoo_client import collect
                    print(f"{code}: collecting completed daily bars and IV history", flush=True)
                    collected = collect(cfg, [code])
                    if collected[0].get("options_status") != "downloaded":
                        raise RuntimeError("IV history refresh failed; existing published reports are retained.")
                bars, options, surface, _ = load_dataset(cfg["data"]["directory"], code)
                model_configs = {}
                for model in models:
                    model_cfg = deepcopy(cfg)
                    model_cfg["forecast"]["model"] = model
                    if dry:
                        model_cfg["model_store"]["database"] = work / "dry-run-models.sqlite3"
                        if mode == "evaluate":
                            # Keep complete long-horizon labels while limiting
                            # the number of origins in this workflow check.
                            model_cfg["backtest"]["initial_sessions"] = max(
                                cfg["backtest"]["initial_sessions"],
                                len(bars) - max(cfg["forecast"]["horizons"]) - 20 * cfg["backtest"]["step_sessions"])
                            model_cfg["backtest"]["max_origins"] = 20
                    model_configs[model] = model_cfg
                signatures = {model: experiment_signature(bars, options, surface, mc) for model, mc in model_configs.items()}
                current = all(_current(destination, cli.artifact_stem(code, model), signatures[model], mode) for model in models)
                comparison_current = False
                if mode == "evaluate":
                    try:
                        previous = json.loads((destination / f"{code}_model_comparison.json").read_text())
                        comparison_current = (previous["models"] == models and
                            (destination / f"{code}_model_comparison.html").exists() and
                            all(previous["experiments"][model]["signature"] == signatures[model] for model in models))
                    except (OSError, ValueError, KeyError):
                        pass
                if not dry and current and (mode == "refresh" or comparison_current):
                    print(f"{code}: data and settings unchanged; saved results reused", flush=True)
                    skipped.append(code)
                    continue
                stage = work / code
                stage.mkdir(parents=True, exist_ok=True)
                # Evidence is reusable only when cli.generate_report accepts
                # its exact data/settings/code signature and score-file hash.
                for model in models:
                    stem = cli.artifact_stem(code, model)
                    for suffix in ("backtest.json", "backtest.csv", "forecast.html", "forecast.json"):
                        source = destination / f"{stem}_{suffix}"
                        if source.exists():
                            shutil.copy2(source, stage / source.name)
                for suffix in ("html", "json"):
                    source = destination / f"{code}_model_comparison.{suffix}"
                    if source.exists():
                        shutil.copy2(source, stage / source.name)
                for model, model_cfg in model_configs.items():
                    model_cfg["report"]["directory"] = stage
                    stem = cli.artifact_stem(code, model)
                    action = "forecast"
                    if mode == "evaluate" and (dry or not _current(destination, stem, signatures[model], mode)):
                        action = "backtest"
                    print(f"{code}: {model} — {action}", flush=True)
                    if cli.main([action, "--symbols", code], config_override=model_cfg) != 0:
                        raise RuntimeError(f"{model} {action} failed; published reports for this ticker were retained.")
                if mode == "evaluate":
                    compare_cfg = deepcopy(cfg)
                    compare_cfg["report"]["directory"] = stage
                    # Dry evaluation settings must match every generated file.
                    if dry:
                        compare_cfg["backtest"] = deepcopy(next(iter(model_configs.values()))["backtest"])
                    if cli.main(["compare", "--symbols", code, "--models", *models], config_override=compare_cfg) != 0:
                        raise RuntimeError("Model comparison failed; published reports were retained.")
                if not dry:
                    suffixes = ["forecast.html", "forecast.json", "calibration.json"]
                    if mode == "evaluate":
                        suffixes += ["backtest.csv", "backtest.json", "forecast_history.jsonl.gz"]
                    for model in models:
                        for suffix in suffixes:
                            source = stage / f"{cli.artifact_stem(code, model)}_{suffix}"
                            if source.exists():
                                # Stage and destination may be on different
                                # volumes; copy beside the target, then replace.
                                temp = destination / f".{source.name}.{work.name}.tmp"
                                shutil.copy2(source, temp)
                                os.replace(temp, destination / source.name)
                    if mode == "evaluate":
                        for suffix in ("html", "json"):
                            source = stage / f"{code}_model_comparison.{suffix}"
                            temp = destination / f".{source.name}.{work.name}.tmp"
                            shutil.copy2(source, temp)
                            os.replace(temp, destination / source.name)
                    shutil.rmtree(stage)
                completed.append({"symbol": code, "as_of_session": str(bars.index[-1].date()),
                                  "reports": str(stage if dry else destination)})
            except Exception as exc:
                failures.append({"symbol": code, "error": str(exc)})
                print(f"{code}: failed — {exc}", flush=True)
    status = "failed" if failures else "succeeded"
    summary = f"{'Dry run: ' if dry else ''}{len(completed)} ticker(s) refreshed; {len(skipped)} unchanged; {len(failures)} failed."
    result = {"status": status, "summary": summary, "completed": completed, "unchanged": skipped, "failures": failures,
              "finished_at": datetime.now(timezone.utc).isoformat(), "mode": mode,
              "note": "Fixed settings are refitted. Hyperparameter optimization is not performed. Daily data changes can make old calibration ineligible until the next evaluation."}
    save_json(work / "result.json", result)
    print(summary, flush=True)
    return 0 if status == "succeeded" else 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    try:
        return execute(args.request)
    except Exception as exc:
        save_json(Path(args.request).parent / "result.json", {"status": "failed", "summary": str(exc)})
        print(f"Scheduled forecast failed: {exc}", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

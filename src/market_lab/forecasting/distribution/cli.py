from __future__ import annotations

import argparse
from copy import deepcopy
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import json
import socket
import sys
import hashlib
import sqlite3
import pandas as pd

from . import config
from .data.storage import load_dataset, save_json, save_csv, json_safe, forecast_ledger
from .engine import forecast
from .backtest import evaluate, summarize, paired_comparisons
from .report import write_report
from .provenance import experiment_signature
from .calibration import attach
from .model_store import ModelStore


def artifact_stem(code, model):
    return code if model == "ensemble" else f"{code}_{model}"


def generate_report(bars, options, surface, cfg, code, source, *, evaluation=None, rows=None):
    out = cfg["report"]["directory"]
    stem = artifact_stem(code, cfg["forecast"]["model"])
    signature = experiment_signature(bars, options, surface, cfg)
    report, distributions = forecast(bars, cfg, code=code, options=options, surface=surface, source=source)
    report["experiment_signature"] = signature
    if evaluation is None:
        summary_path, rows_path = out/f"{stem}_backtest.json", out/f"{stem}_backtest.csv"
        if summary_path.exists() and rows_path.exists():
            cached = json.loads(summary_path.read_text())
            if (cached.get("experiment_signature") == signature and cached.get("schema_version") == 2
                    and cached.get("rows_sha256") == hashlib.sha256(rows_path.read_bytes()).hexdigest()):
                evaluation = cached
                rows = pd.read_csv(rows_path, keep_default_na=False)
    records = [] if rows is None else rows[rows.variant == "raw"].to_dict("records")
    artifacts = attach(report, distributions, records, cfg)
    # Keep the original JSON contract and default display. Fitting a correction
    # alone is not evidence to promote it; expose adjusted results explicitly.
    report["default_estimate"] = "raw"
    for row in report["forecasts"]:
        corrected = {k: v for k, v in row.items() if k not in {"raw", "calibration"}}
        row.update(row["raw"])
        row["calibrated"] = corrected if row["calibration"]["status"] == "applied" else None
    if evaluation is not None:
        report["evaluation"] = evaluation
        # Current feature availability can differ from earlier price-only fits.
        # Surface recent matching-input evidence instead of borrowing those scores.
        keys = []
        for row in report["forecasts"]:
            eligible = rows[(rows.model == report["model"]) & (rows.variant == "raw")
                            & (rows.horizon_sessions == row["horizon_sessions"])
                            & (rows.feature_key == row["calibration"]["feature_key"])]
            keys.append(eligible[["origin", "horizon_sessions"]])
        current = rows.merge(pd.concat(keys), on=["origin", "horizon_sessions"], how="inner", validate="many_to_one")
        paired, differences = paired_comparisons(current, cfg)
        report["current_feature_evaluation"] = {"scores": summarize(current, cfg), "paired_scores": paired,
                                                "calibration_comparisons": differences}
    else:
        report["notes"].append("No matching completed backtest was found. Run backtest after changing data, models or calibration settings to build eligible correction history.")
    report["related_reports"] = [{"model": model, "file": f"{artifact_stem(code, model)}_forecast.html"}
                                  for model in ("ensemble", "markov", "dtmc", "dtmc2", "hmm", "analog", "historical")
                                  if model != report["model"] and (out/f"{artifact_stem(code, model)}_forecast.html").exists()]
    if (out/f"{code}_model_comparison.html").exists():
        report["related_reports"].append({"model": "model comparison", "file": f"{code}_model_comparison.html"})
    save_json(out/f"{stem}_calibration.json", {"schema_version": 2, "symbol": code,
              "as_of_session": report["as_of_session"], "experiment_signature": signature,
              "settings": cfg["calibration"], "horizons": artifacts})
    save_json(out/f"{stem}_forecast.json", report)
    path = write_report(report, out/f"{stem}_forecast.html")
    print(f"Forecast: {path}", flush=True)
    for row in report["forecasts"]:
        evidence = row["calibration"]
        corrected = row["calibrated"]
        adjusted_text = f"{corrected['p_up']:.1%}" if corrected else "unavailable"
        print(f"  {row['horizon_sessions']:>3} sessions | original P(up) {row['p_up']:.1%} | "
              f"adjusted {adjusted_text} | {evidence['status']} "
              f"({evidence['samples']} outcomes / {evidence['disjoint_windows']} disjoint windows)", flush=True)


def parser():
    p = argparse.ArgumentParser(description="Market Lab stock probability research")
    p.add_argument("--config", default=None, help="defaults to config/forecasting.toml")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("collect", "snapshot", "forecast", "backtest", "demo", "doctor", "serve", "models", "compare"):
        cmd = sub.add_parser(name)
        if name not in {"demo", "doctor", "serve"}:
            cmd.add_argument("--symbols", nargs="+", help="US symbols, e.g. AAPL MSFT")
        if name in {"forecast", "backtest", "demo"}:
            cmd.add_argument("--horizons", help="Comma separated sessions or inclusive range, e.g. 1:252")
            cmd.add_argument("--model", choices=["ensemble", "markov", "analog", "historical", "dtmc", "dtmc2", "hmm"])
        if name == "collect":
            cmd.add_argument("--end", help="Last New York session date to request")
            cmd.add_argument("--price-only", action="store_true")
        if name == "demo":
            cmd.add_argument("--backtest", action="store_true")
        if name == "serve":
            cmd.add_argument("--port", type=int, default=8767)
        if name == "compare":
            cmd.add_argument("--models", nargs="+", default=["ensemble", "markov", "dtmc", "dtmc2", "hmm"],
                             choices=["ensemble", "markov", "dtmc", "dtmc2", "hmm", "analog"])
    from .strangle_cli import add_parser
    add_parser(sub)
    from .spreads_cli import add_parser as add_spreads
    add_spreads(sub)
    return p


def main(argv=None, *, config_override=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "strangle":
            from .strangle_cli import run
            return run(args)
        if args.command == "spread":
            from .spreads_cli import run
            return run(args)
        cfg = config.load(args.config) if config_override is None else deepcopy(config_override)
        if getattr(args, "horizons", None):
            cfg["forecast"]["horizons"] = config.horizons(args.horizons)
        if getattr(args, "model", None):
            cfg["forecast"]["model"] = args.model
        config.validate(cfg)
        codes = [config.symbol(s) for s in (getattr(args, "symbols", None) or cfg["universe"]["symbols"])]
        if args.command == "serve":
            from .web import serve
            serve(cfg["report"]["directory"], args.port, opend_config=cfg["moomoo"])
        elif args.command == "models":
            print(json.dumps(ModelStore(cfg["model_store"]["database"]).latest(codes), indent=2))
        elif args.command == "compare":
            from .comparison import compare
            for code in codes:
                print(f"Comparison: {compare(cfg, code, args.models)}")
        elif args.command == "doctor":
            m = cfg["moomoo"]
            try:
                sdk_version = version("moomoo-api")
            except PackageNotFoundError:
                sdk_version = "not installed"
            with socket.create_connection((m["host"], m["port"]), timeout=3):
                pass
            print(f"TCP reachable: {m['host']}:{m['port']}; moomoo-api {sdk_version}. Quote entitlements not checked.")
        elif args.command in {"collect", "snapshot"}:
            from .data.moomoo_client import collect, snapshot
            if args.command == "collect":
                result = collect(cfg, codes, end=args.end, price_only=args.price_only)
            else:
                result = snapshot(cfg, codes)
            print(json.dumps(json_safe(result), indent=2))
        else:
            if args.command == "demo":
                from .demo import synthetic_data
                bars, options = synthetic_data()
                cfg = deepcopy(cfg)
                cfg["report"]["directory"] /= "demo"
                datasets = [("SYNTHETIC", bars, options, None, {"source": "synthetic"})]
            else:
                datasets = [(code, *load_dataset(cfg["data"]["directory"], code)) for code in codes]
            for code, bars, options, surface, meta in datasets:
                out = cfg["report"]["directory"]
                stem = artifact_stem(code, cfg["forecast"]["model"])
                source = meta.get("source", "unknown")
                evaluation, rows = None, None
                if args.command == "backtest" or getattr(args, "backtest", False):
                    signature = experiment_signature(bars, options, surface, cfg)
                    ledger_path = out/f"{stem}_forecast_history.jsonl.gz"
                    with forecast_ledger(ledger_path, {"schema_version": 2, "symbol": code,
                                         "experiment_signature": signature, "backtest_settings": cfg["backtest"],
                                         "calibration_settings": cfg["calibration"],
                                         "note": "Retrospective forecasts with eventual outcomes; label_end controls their availability."}) as write:
                        evaluation, rows = evaluate(bars, cfg, code=code, options=options, surface=surface,
                                                    source=source, progress=lambda s: print(s, flush=True), on_record=write)
                    csv_path = save_csv(out/f"{stem}_backtest.csv", rows)
                    evaluation.update(experiment_signature=signature, backtest_settings=cfg["backtest"],
                                      calibration_settings=cfg["calibration"], ledger=ledger_path.name,
                                      rows_sha256=hashlib.sha256(csv_path.read_bytes()).hexdigest())
                    save_json(out/f"{stem}_backtest.json", evaluation)
                    print(f"Backtest: {out / (stem + '_backtest.json')}")
                generate_report(bars, options, surface, cfg, code, source, evaluation=evaluation, rows=rows)
        return 0
    except (ValueError, RuntimeError, OSError, KeyError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

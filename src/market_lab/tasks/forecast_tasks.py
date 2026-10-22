"""Scheduled refresh/evaluation of the sibling stock-probability project."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tomllib
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class ForecastParams(BaseModel):
    source: Literal["forecast_watchlist", "watchlist", "tickers"] = Field(
        "forecast_watchlist", description="Use the simulation project's configured tickers, market_lab's US watchlist, or a list below.")
    tickers: list[str] | None = Field(None, description="Used only for 'Tickers I list'. US stocks only.")
    models: list[Literal["ensemble", "markov", "dtmc", "dtmc2", "hmm"]] = Field(
        default_factory=lambda: ["ensemble", "markov", "dtmc", "dtmc2", "hmm"], min_length=2)
    collect_data: bool = Field(True, title="Refresh daily data", description="Fetch completed daily bars and underlying IV history before fitting.")
    timeout_minutes: int = Field(120, ge=5, le=1440, title="Run time limit (minutes)",
                                 description="The scheduler runs one job at a time. Large watchlists and backtests can delay other jobs.")

    @field_validator("tickers")
    @classmethod
    def clean_tickers(cls, values):
        if not values:
            return None
        codes = []
        for value in values:
            code = value.strip().upper()
            if not code.startswith("US."):
                code = "US." + code
            if not re.fullmatch(r"US\.[A-Z0-9][A-Z0-9.-]*", code):
                raise ValueError("Enter US stock tickers, for example AAPL or US.MSFT.")
            codes.append(code)
        return list(dict.fromkeys(codes))

    @field_validator("models")
    @classmethod
    def unique_models(cls, values):
        values = list(dict.fromkeys(values))
        if len(values) < 2:
            raise ValueError("Select at least two models for comparison.")
        return values

    @model_validator(mode="after")
    def explicit_tickers(self):
        if self.source == "tickers" and not self.tickers:
            raise ValueError("Provide tickers when choosing 'Tickers I list'.")
        return self


def _root() -> Path:
    default = Path(__file__).resolve().parents[3].parent / "market_lab_sim"
    return Path(os.environ.get("MARKET_LAB_SIM_ROOT") or default).expanduser().resolve()


def _targets(params, root):
    if params.source == "tickers":
        return params.tickers
    if params.source == "watchlist":
        from market_lab.watchlist import load_watchlist
        from market_lab.data.router import market_of
        values = [t.ticker for t in load_watchlist() if market_of(t.ticker) == "US"]
    else:
        with (root / "config.toml").open("rb") as stream:
            values = tomllib.load(stream)["universe"]["symbols"]
    return ForecastParams.clean_tickers(values) or []


def _run(params, ctx, mode):
    from .kinds import Outcome

    root = _root()
    if not (root / "src/market_lab_sim/scheduled.py").is_file():
        return Outcome("failed", "The probability simulation project is unavailable or needs the scheduling integration.")
    targets = _targets(params, root)
    if not targets:
        return Outcome("insufficient_data", "No US stock tickers in the selected watchlist.")
    if ctx.mode == "dry_run":
        targets = targets[:1]
    work = root / "work" / "scheduled_runs" / ctx.run_id
    work.mkdir(parents=True, exist_ok=True)
    request = work / "request.json"
    request.write_text(json.dumps({"mode": mode, "dry_run": ctx.mode == "dry_run", "symbols": targets,
                                   "models": params.models, "collect_data": params.collect_data,
                                   "report_directory": os.environ.get("MARKET_LAB_SIM_REPORT_DIR")}), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-u", "-m", "market_lab_sim.scheduled", "--request", str(request)]
    log = work / "run.log"
    ctx.progress(f"Starting {mode} for {len(targets)} ticker(s)")
    deadline = time.monotonic() + params.timeout_minutes * 60
    interrupted = None
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.Popen(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT)
        try:
            last_line = ""
            while process.poll() is None:
                if ctx.should_stop() or time.monotonic() >= deadline:
                    interrupted = "Stopped at scheduler shutdown" if ctx.should_stop() else "Run time limit reached"
                    break
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                with log.open("rb") as reader:
                    reader.seek(max(0, log.stat().st_size - 2000))
                    lines = reader.read().decode("utf-8", errors="replace").splitlines()
                line = lines[-1][:300] if lines else ""
                if line and line != last_line:
                    ctx.progress(line)
                    last_line = line
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    result_file = work / "result.json"
    result = json.loads(result_file.read_text()) if result_file.exists() else {}
    result["log_file"] = str(log)
    inputs = {"symbols": targets, "models": params.models, "mode": mode,
              "scheduled_for": ctx.scheduled_for.isoformat(), "dry_run": ctx.mode == "dry_run"}
    if interrupted:
        return Outcome("failed", interrupted + "; completed ticker results remain available.", inputs=inputs, result=result)
    if process.returncode != 0:
        return Outcome("failed", result.get("summary", "Forecast job failed; see the saved run log."), inputs=inputs, result=result)
    return Outcome(result.get("status", "failed"), result.get("summary", "No job summary was returned."), inputs=inputs, result=result)


def forecast_kinds():
    from .kinds import Kind

    def describe(p, action):
        target = ", ".join(p.tickers or []) if p.source == "tickers" else (
            "the US watchlist" if p.source == "watchlist" else "the forecast watchlist")
        return f"{action} {len(p.models)} probability models for {target}"

    return [
        Kind(name="refresh_price_forecasts", label="Refresh price forecasts and matrices",
             summary="Refit rolling transition matrices and HMM parameters using completed daily data, then refresh the saved forecasts.",
             params_model=ForecastParams, run=lambda p, c: _run(p, c, "refresh"),
             describe=lambda p: describe(p, "Refresh"),
             default_schedule={"type": "weekly_at", "time": "00:30", "tz": "America/New_York", "weekdays": [1, 2, 3, 4, 5]},
             dry_run_note="Runs the selected models for one ticker in an isolated folder. It can collect real data, but does not replace published reports or production model fits. This refits fixed settings; it does not search hyperparameters."),
        Kind(name="evaluate_price_forecasts", label="Evaluate and calibrate price forecasts",
             summary="Rerun chronological evaluations and probability calibration, then publish a model comparison. This can be a long job.",
             params_model=ForecastParams, run=lambda p, c: _run(p, c, "evaluate"),
             describe=lambda p: describe(p, "Evaluate and calibrate"),
             default_schedule={"type": "weekly_at", "time": "02:00", "tz": "America/New_York", "weekdays": [5]},
             dry_run_note="Runs a shortened chronological evaluation for one ticker in an isolated folder. It checks the workflow and is not evidence of predictive quality. Live runs use the full configured evaluation. No hyperparameters are selected automatically."),
    ]

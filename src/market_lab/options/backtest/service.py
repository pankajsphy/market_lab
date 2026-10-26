"""Run and store strategy-backtest comparisons -- the logic behind the routes.

Lifted from market_lab_sim's standalone web server. What it validated stays
validated here: the browser never supplies a local path, every setting is
type-checked against the rules dataclass, a recording must be restored with
the exact strategy and ratio it was recorded with, and a run only appears in
history once all of its files are written.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path

import pandas as pd

from market_lab.forecasting.distribution.config import symbol
from market_lab.forecasting.distribution.data.storage import save_csv, save_json

from . import catalog
from .packages import PackageStructure, compare_targets as compare_packages
from .spreads import SpreadRules, SpreadStructure, compare_targets as compare_spreads
from .spreads_cli import synthetic_spreads
from .strangle import StrangleRules, compare_targets
from .strangle_cli import synthetic_strangles
from .synthetic import synthetic_packages

ROOT = Path(__file__).resolve().parents[4] / "outputs" / "options_backtest"
RUN_ID = re.compile(r"[a-f0-9]{32}")
EXAMPLES = ("quotes.csv", "entries.csv", "sessions.csv")
MAX_BODY = 25 * 1024 * 1024


def _require_finite(*values) -> None:
    import math

    def walk(v):
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError(f"Invalid numeric value: {v}")
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for v in values:
        walk(v)


SPREADS = ("ratio_spread", "backspread")


def spread_structure(payload: dict):
    """The structure for a strategy: None for the strangle, else a spread or package structure."""
    strategy = payload.get("strategy", "strangle")
    if strategy != "strangle" and strategy not in catalog.STRATEGIES:
        raise ValueError("Choose a strategy from the list.")
    kind = SpreadStructure if strategy in SPREADS else PackageStructure
    settings = payload.get("structure", {})
    if not isinstance(settings, dict) or set(settings) - (set(kind.__dataclass_fields__) - {"strategy"}):
        raise ValueError("Unrecognized strategy structure settings.")
    if strategy == "strangle":
        if settings:
            raise ValueError("Structure settings do not apply to a strangle.")
        return None
    for key in ("long_count", "short_count"):
        if settings.get(key) is not None and type(settings[key]) is not int:
            raise ValueError(f"{key} must be a positive integer.")
    if "capital_basis" in settings and type(settings["capital_basis"]) not in (int, float):
        raise ValueError("Reference capital must be a positive number.")
    return kind(strategy=strategy, **settings)


def demo_frames(structure):
    if structure is None:
        return synthetic_strangles()
    if isinstance(structure, SpreadStructure):
        return synthetic_spreads(structure)
    return synthetic_packages(structure)


def _engine(structure):
    """(compare function, implementation files) for a structure."""
    if structure is None:
        return compare_targets, ("strangle.py",)
    if isinstance(structure, SpreadStructure):
        return compare_spreads, ("spreads.py", "packages.py", "catalog.py", "strangle.py")
    return compare_packages, ("packages.py", "catalog.py", "strangle.py")


def run_comparison(payload: dict, *, recordings=None):
    """Validate a browser request and run it; never accept a local path from the browser."""
    if not isinstance(payload, dict) or payload.get("mode") not in {"demo", "upload", "opend"}:
        raise ValueError("Choose the synthetic demo, an OpenD recording or historical CSV files.")
    # The standalone server parsed JSON with NaN/Infinity refused; Starlette
    # accepts them, so non-finite numbers are refused here instead.
    _require_finite(payload.get("targets"), payload.get("rules"), payload.get("structure"))
    targets = payload.get("targets", [.10, .15])
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 10
            or any(type(t) not in (int, float) for t in targets)):
        raise ValueError("Supply between one and ten numeric profit targets.")
    structure = spread_structure(payload)
    rule_type = SpreadRules if structure else StrangleRules
    settings = payload.get("rules", {})
    allowed = set(rule_type.__dataclass_fields__) - {"take_profit"}
    if not isinstance(settings, dict) or set(settings) - allowed:
        raise ValueError("Unrecognized strategy settings.")
    for name, value in settings.items():
        if value is None and name not in {"stop_loss", "remaining_max_minutes"}:
            raise ValueError(f"Enter a value for {name}.")
        if name != "remaining_leg" and value is not None and type(value) not in (int, float):
            raise ValueError(f"{name} must be a number.")
    rules = rule_type(**settings)
    codes = payload.get("symbols", [])
    if not isinstance(codes, list) or any(not isinstance(c, str) for c in codes):
        raise ValueError("Stock symbols must be a list of US tickers.")
    cutoff = payload.get("validation_date") or None
    if cutoff is not None:
        if not isinstance(cutoff, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cutoff):
            raise ValueError("Validation date must use YYYY-MM-DD.")
        cutoff = pd.Timestamp(cutoff).tz_localize("America/New_York").tz_convert("UTC")
    input_files = None
    recording = None
    if payload["mode"] == "demo":
        if codes:
            raise ValueError("The synthetic demo uses DEMO; upload quotes to test real stocks.")
        quotes, trades, sessions = demo_frames(structure)
        source = "synthetic_mechanics_only"
    elif payload["mode"] == "opend":
        if recordings is None:
            raise ValueError("OpenD recordings are unavailable on this server.")
        recording, frames, input_files = recordings.frames(payload.get("recording_id"))
        expected = recording["structure"]
        actual = ({k: getattr(structure, k) for k in expected} if structure else {})
        if payload.get("strategy", "strangle") != recording["strategy"] or actual != expected:
            raise ValueError("Restore the recording's strategy and contract ratio before comparing it.")
        quotes, trades, sessions = frames
        source = "moomoo_opend_recording"
    else:
        inputs = payload.get("inputs", {})
        if not isinstance(inputs, dict) or not all(isinstance(inputs.get(k), str) and inputs[k].strip()
                                                  for k in ("quotes", "trades", "sessions")):
            raise ValueError("Upload all three CSVs: option quotes, trade entries and exchange sessions.")
        if sum(len(inputs[k]) for k in ("quotes", "trades", "sessions")) > MAX_BODY:
            raise ValueError("Upload three CSVs with a combined size below 25 MB.")
        quotes, trades, sessions = (pd.read_csv(StringIO(inputs[k])) for k in ("quotes", "trades", "sessions"))
        input_files = {k: {"sha256": hashlib.sha256(inputs[k].encode("utf-8")).hexdigest()}
                       for k in ("quotes", "trades", "sessions")}
        source = "user_supplied_contract_quotes"
        if "symbol" not in trades or not trades.symbol.map(lambda v: isinstance(v, str)).all():
            raise ValueError("Trade entries need a symbol column with US ticker strings.")
        if codes:
            trades = trades[trades.symbol.map(symbol).isin({symbol(c) for c in codes})]
            if trades.empty:
                raise ValueError("No trade entries match those stocks. Leave the stock filter blank to use all entries.")
    engine, files = _engine(structure)
    summary, ledger = engine(quotes, trades, sessions, targets=targets, rules=rules, validation_start=cutoff,
                             **({"structure": structure} if structure else {}))
    here = Path(__file__).parent
    summary.update(source=source, input_files=input_files, input_symbols=sorted(ledger.symbol.unique()),
                   implementation_sha256=hashlib.sha256(b"".join((here / f).read_bytes() for f in files)).hexdigest())
    if recording:
        summary["recording_id"] = recording["id"]
        summary["recording_status"] = recording["status"]
        summary["notes"].append("OpenD snapshots were recorded locally at approximately ten-second intervals; snapshot update_time is the freshness proxy. This is sampled forward data, not historical NBBO or a forecast. Moves between samples can be missed.")
    return summary, ledger


# ------------------------------------------------------------------- runs


def run_dir(run_id: str, root: Path = ROOT) -> Path:
    if not RUN_ID.fullmatch(run_id or ""):
        raise ValueError("Invalid saved-run identifier.")
    folder = (root / "runs" / run_id).resolve()
    if not folder.is_relative_to(root.resolve()):
        raise ValueError("Invalid saved-run directory.")
    return folder


def save_run(summary: dict, ledger: pd.DataFrame, root: Path = ROOT) -> dict:
    run_id = uuid.uuid4().hex
    summary.update(run_id=run_id, created_at=datetime.now(timezone.utc).isoformat())
    folder = run_dir(run_id, root)
    save_csv(folder / "trades.csv", ledger)
    save_json(folder / "ledger.json", ledger.to_dict("records"))
    save_json(folder / "summary.json", summary)  # Published last: only complete runs appear in history.
    return {"summary": summary, "ledger": ledger.to_dict("records"), "downloads": downloads(run_id)}


def downloads(run_id: str) -> dict:
    prefix = f"/api/options/backtest/runs/{run_id}"
    return {"summary": prefix + "/summary.json", "trades": prefix + "/trades.csv"}


def list_runs(root: Path = ROOT) -> list[dict]:
    runs = []
    for folder in sorted((root / "runs").glob("*")):
        if RUN_ID.fullmatch(folder.name) and folder.resolve().is_relative_to(root.resolve()):
            try:
                summary = json.loads((folder / "summary.json").read_text())
            except (OSError, ValueError):
                continue
            runs.append({key: summary.get(key) for key in
                         ("run_id", "created_at", "source", "input_symbols", "input_trades", "targets", "strategy", "structure")})
    return sorted(runs, key=lambda r: r["created_at"] or "", reverse=True)[:50]


def load_run(run_id: str, root: Path = ROOT) -> dict:
    folder = run_dir(run_id, root)
    return {"summary": json.loads((folder / "summary.json").read_text()),
            "ledger": json.loads((folder / "ledger.json").read_text()), "downloads": downloads(run_id)}


def run_file(run_id: str, name: str, root: Path = ROOT) -> Path:
    if name not in ("summary.json", "trades.csv"):
        raise ValueError("Unknown saved-run file.")
    folder = run_dir(run_id, root)
    path = (folder / name).resolve()
    # A file symlinked out of the run folder must not be served.
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError("This saved run is unavailable.")
    return path


def example_csv(name: str, query: dict) -> str:
    """A synthetic sample input, shaped for the chosen strategy and ratio."""
    if name not in EXAMPLES:
        raise ValueError("Unknown example file.")
    settings = {k: query[k] for k in ("option_type", "long_count", "short_count", "capital_basis") if query.get(k)}
    for key in ("long_count", "short_count"):
        if key in settings:
            settings[key] = int(settings[key])
    if "capital_basis" in settings:
        settings["capital_basis"] = float(settings["capital_basis"])
    structure = spread_structure({"strategy": query.get("strategy", "strangle"), "structure": settings})
    return demo_frames(structure)[EXAMPLES.index(name)].to_csv(index=False)

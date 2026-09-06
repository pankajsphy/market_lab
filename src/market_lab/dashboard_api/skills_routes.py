"""FastAPI routes that run the repo's analysis skills from the UI.

The skills under `.claude/skills/` are two things at once: a `SKILL.md` that
tells Claude how to narrate a result, and a plain Python script that computes
it. This router uses only the second half -- `analyze_ticker.py` and
`backtest_setup.py` both speak `--json` -- so a click in the browser gets the
same numbers Claude would quote, deterministically, with no model in the loop
and no API key.

Each script is run as a subprocess rather than imported. They are CLIs that
call `sys.exit`, mutate process-wide state (the data router installs a stdout
logging handler at import) and can block on a broker socket; a subprocess
keeps all of that out of the API process and makes the timeout enforceable.

Routes:
    GET  /api/skills          -- catalog for the picker UI
    POST /api/skills/run      -- run one skill, return its parsed JSON
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from market_lab.horizons import HORIZONS
from market_lab.probabilities.measure import EXIT_RULES
from market_lab.strategies.registry import SETUP_REGISTRY

router = APIRouter(prefix="/api/skills")

# repo root: .../src/market_lab/dashboard_api/skills_routes.py -> up 4
_REPO_ROOT = Path(__file__).resolve().parents[3]
_SKILLS_DIR = _REPO_ROOT / ".claude" / "skills"

# Hard cap. `ticker-analysis` walks a 4-rung ladder and backtests every setup
# in the registry, which is genuinely slow on a cold cache; `setup-backtest`
# with --optimize sweeps a grid. Both are well under this in practice.
_TIMEOUT_SECONDS = 300


class SkillRunRequest(BaseModel):
    skill: str
    ticker: str
    # setup-backtest only; ignored by ticker-analysis.
    setup: Optional[str] = None
    horizon: str = "swing"
    exit_rule: str = "fixed"
    stop_atr: float = 1.0
    target_atr: float = 1.0
    account_balance: Optional[float] = None
    risk_pct: float = 1.0
    optimize: bool = False
    compare_horizons: bool = False
    no_sentiment: bool = False
    setup_lookback: int = Field(380, ge=30, le=5000)


def _catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": "ticker-analysis",
            "name": "Ticker analysis",
            "description": (
                "Trend, structure, liquidity, wave count and volume profile across the "
                "daily/4h/1h/15min ladder, plus every registry setup backtested on this "
                "ticker's own history and the levels live right now."
            ),
            "params": ["ticker", "setup_lookback", "no_sentiment"],
        },
        {
            "id": "setup-backtest",
            "name": "Setup backtest",
            "description": (
                "One named setup on one ticker at a chosen horizon: hit rate with its "
                "Wilson lower bound, expectancy in R, drawdown, and pricing for every "
                "level still live."
            ),
            "params": [
                "ticker", "setup", "horizon", "exit_rule", "stop_atr", "target_atr",
                "account_balance", "risk_pct", "optimize", "compare_horizons",
                "no_sentiment",
            ],
            "setups": sorted(SETUP_REGISTRY),
            "horizons": {
                key: {"ktype": h.ktype, "lookback_days": h.lookback_days, "note": h.note}
                for key, h in HORIZONS.items()
            },
            "exit_rules": sorted(EXIT_RULES),
        },
    ]


_SCRIPTS = {
    "ticker-analysis": _SKILLS_DIR / "ticker-analysis" / "scripts" / "analyze_ticker.py",
    "setup-backtest": _SKILLS_DIR / "setup-backtest" / "scripts" / "backtest_setup.py",
}


def _argv(req: SkillRunRequest) -> list[str]:
    ticker = req.ticker.strip().upper()
    if not ticker:
        raise HTTPException(status_code=400, detail="ticker is required")

    if req.skill == "ticker-analysis":
        argv = [ticker, "--json", "--setup-lookback", str(req.setup_lookback)]
        if req.no_sentiment:
            argv.append("--no-sentiment")
        return argv

    if not req.setup:
        raise HTTPException(status_code=400, detail="setup is required for setup-backtest")
    if req.setup not in SETUP_REGISTRY:
        raise HTTPException(status_code=400, detail=f"unknown setup {req.setup!r}")
    if req.horizon not in HORIZONS:
        raise HTTPException(status_code=400, detail=f"unknown horizon {req.horizon!r}")
    if req.exit_rule not in EXIT_RULES:
        raise HTTPException(status_code=400, detail=f"unknown exit rule {req.exit_rule!r}")

    argv = [
        ticker, req.setup, "--json",
        "--horizon", req.horizon,
        "--exit-rule", req.exit_rule,
        "--stop-atr", str(req.stop_atr),
        "--target-atr", str(req.target_atr),
        "--risk-pct", str(req.risk_pct),
    ]
    if req.account_balance is not None:
        argv += ["--account-balance", str(req.account_balance)]
    if req.optimize:
        argv.append("--optimize")
    if req.compare_horizons:
        argv.append("--compare-horizons")
    if req.no_sentiment:
        argv.append("--no-sentiment")
    return argv


@router.get("")
def list_skills() -> list[dict[str, Any]]:
    return _catalog()


@router.post("/run")
def run_skill(req: SkillRunRequest) -> dict[str, Any]:
    script = _SCRIPTS.get(req.skill)
    if script is None:
        raise HTTPException(status_code=400, detail=f"unknown skill {req.skill!r}")
    if not script.exists():
        raise HTTPException(status_code=500, detail=f"skill script missing: {script}")

    cmd = [sys.executable, str(script), *_argv(req)]
    try:
        proc = subprocess.run(
            cmd,
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=504,
            detail=f"{req.skill} timed out after {_TIMEOUT_SECONDS}s",
        ) from exc

    if proc.returncode != 0:
        # stderr is where these scripts put diagnostics; the tail is the part
        # that says why, without dumping a full traceback into the browser.
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise HTTPException(
            status_code=502,
            detail=f"{req.skill} failed (exit {proc.returncode}): {' / '.join(tail) or 'no output'}",
        )

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"{req.skill} did not emit valid JSON: {proc.stdout[:200]!r}",
        ) from exc

    # stderr carries the router's stale-feed and connection warnings, which
    # are worth surfacing next to the numbers rather than swallowing.
    warnings = [ln for ln in (proc.stderr or "").splitlines() if ln.strip()][-10:]
    return {"skill": req.skill, "result": payload, "warnings": warnings}

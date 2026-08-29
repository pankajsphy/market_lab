"""Resolves the screener's stock universe from config/universe.yaml (NASDAQ
seed list + extra tickers) and a separate ASX watchlist CSV into a flat,
deduplicated list of tickers to scan.

NASDAQ tickers are bare symbols (e.g. "AAPL") -- market_lab.data.router
qualifies them to "US.AAPL" internally when routing to Moomoo/Futu OpenD.
ASX tickers keep their ".AX" suffix (e.g. "BHP.AX") since that's how the
router recognizes the ASX/yfinance path.

ASX watchlist entries are marked `bypass_filters=True`: that list is
entirely hand-curated (add/remove a ticker by editing the CSV), so unlike
the auto-sourced NASDAQ seed list, it doesn't need a fundamental-quality
gate -- a ticker you deliberately added stays tracked and scored until you
remove it from the file, pass or fail on market cap/float/EPS/etc.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_UNIVERSE_CONFIG = REPO_ROOT / "config" / "universe.yaml"


@dataclass(frozen=True)
class UniverseTicker:
    ticker: str
    market: str  # "NASDAQ" | "ASX"
    bypass_filters: bool = False  # ASX watchlist entries: hand-picked, always scored


def _load_asx_watchlist(path: Path) -> list[str]:
    if not path.exists():
        raise FileNotFoundError(f"ASX watchlist file not found: {path}")
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None or "ticker" not in [c.strip() for c in reader.fieldnames]:
            raise ValueError(f"{path}: expected a 'ticker' column, got {reader.fieldnames}")
        return [row["ticker"].strip() for row in reader if row.get("ticker", "").strip()]


def load_universe(config_path: Path | str = DEFAULT_UNIVERSE_CONFIG) -> list[UniverseTicker]:
    """Load and resolve the full screener universe (NASDAQ + ASX), deduplicated.

    Args:
        config_path: path to universe.yaml. The ASX watchlist path inside
            it is resolved relative to the repo root (or used as-is if
            already absolute), not relative to config_path's directory.

    Returns:
        Deduplicated list of UniverseTicker, NASDAQ entries first (in the
        order given in config), then ASX.
    """
    config_path = Path(config_path)
    with config_path.open() as f:
        config = yaml.safe_load(f) or {}

    nasdaq_cfg = config.get("nasdaq", {}) or {}
    seed = list(nasdaq_cfg.get("seed_tickers", []) or [])
    extra = list(nasdaq_cfg.get("extra_tickers", []) or [])

    seen: set[str] = set()
    tickers: list[UniverseTicker] = []
    for t in seed + extra:
        t = t.strip().upper()
        if t and t not in seen:
            seen.add(t)
            tickers.append(UniverseTicker(ticker=t, market="NASDAQ"))

    asx_cfg = config.get("asx", {}) or {}
    watchlist_file = asx_cfg.get("watchlist_file")
    if watchlist_file:
        watchlist_path = Path(watchlist_file)
        if not watchlist_path.is_absolute():
            watchlist_path = REPO_ROOT / watchlist_path
        for t in _load_asx_watchlist(watchlist_path):
            t = t.strip().upper()
            if t and t not in seen:
                seen.add(t)
                tickers.append(UniverseTicker(ticker=t, market="ASX", bypass_filters=True))

    return tickers

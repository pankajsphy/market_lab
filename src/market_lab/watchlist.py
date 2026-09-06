"""The list of tickers this repo measures setup probabilities over.

Deliberately separate from `screener.universe`, which resolves the *screener's*
universe from `config/universe.yaml` and answers a different question ("what
should this weekend's fundamental screen look at?"). This one is the
probability sweep's input: a flat, hand-editable file, one row per name,
seeded from that universe but free to diverge from it.

Ticker spellings are whatever `data.router` wants -- bare symbols for US
("AAPL", qualified to "US.AAPL" internally) and ".AX"-suffixed for ASX
("KCN.AX"). `market` may be left blank in the file, in which case
`router.market_of` fills it in.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from market_lab.data.router import market_of

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WATCHLIST = REPO_ROOT / "config" / "watchlist.csv"


@dataclass(frozen=True)
class WatchlistTicker:
    ticker: str
    market: str  # "US" | "HK" | "SH" | "SZ" | "AU"
    name: str = ""
    notes: str = ""


def load_watchlist(path: Path | str = DEFAULT_WATCHLIST) -> list[WatchlistTicker]:
    """Load the watchlist CSV, deduplicated, in file order.

    Args:
        path: CSV with a `ticker` column; optional `market`, `name`, `notes`.

    Raises:
        FileNotFoundError: if `path` doesn't exist.
        ValueError: if the file has no `ticker` column.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Watchlist file not found: {path}")

    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        fields = [c.strip() for c in (reader.fieldnames or [])]
        if "ticker" not in fields:
            raise ValueError(f"{path}: expected a 'ticker' column, got {reader.fieldnames}")

        seen: set[str] = set()
        out: list[WatchlistTicker] = []
        for row in reader:
            ticker = (row.get("ticker") or "").strip().upper()
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)
            out.append(
                WatchlistTicker(
                    ticker=ticker,
                    market=(row.get("market") or "").strip().upper() or market_of(ticker),
                    name=(row.get("name") or "").strip(),
                    notes=(row.get("notes") or "").strip(),
                )
            )

    return out

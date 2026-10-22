"""Immutable issued forecasts, with outcomes recorded only after realization."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from market_lab.data.router import market_of

# Shared forecasting data folder (gitignored), not inside this subpackage.
DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "forecasts.db"
_FIELDS = (
    "symbol", "market", "timeframe", "as_of", "target_bar_end", "p_up",
    "p_not_up", "model_version", "coverage", "data_freshness", "no_call_reason",
)


class ForecastStore:
    def __init__(self, path: str | Path = DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS forecasts (
                id INTEGER PRIMARY KEY,
                symbol TEXT NOT NULL, market TEXT NOT NULL,
                timeframe TEXT NOT NULL, as_of TEXT NOT NULL,
                target_bar_end TEXT, p_up REAL, p_not_up REAL,
                model_version TEXT NOT NULL, coverage INTEGER NOT NULL,
                data_freshness TEXT NOT NULL, no_call_reason TEXT,
                issued_at TEXT NOT NULL, outcome_up INTEGER,
                UNIQUE(symbol, timeframe, as_of, model_version)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_forecasts_symbol_date ON forecasts(symbol, as_of DESC)")

    def _connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def issue(self, record: dict) -> None:
        """An identical retry is fine, but never revise an already issued P(up)."""
        payload = {key: record.get(key) for key in _FIELDS}
        payload["symbol"] = str(payload["symbol"]).strip().upper()
        if not payload["symbol"] or not payload["as_of"] or not payload["model_version"]:
            raise ValueError("symbol, as_of and model_version are required")
        if payload["market"] != market_of(payload["symbol"]):
            raise ValueError("market does not match symbol")
        p = payload["p_up"]
        if p is None:
            if not payload["no_call_reason"]:
                raise ValueError("no-call requires a reason")
        elif not (0 <= float(p) <= 1 and payload["p_not_up"] is not None
                   and abs(float(p) + float(payload["p_not_up"]) - 1) < 1e-9):
            raise ValueError("probabilities must be complementary and between 0 and 1")
        cols = ", ".join(_FIELDS)
        params = ", ".join("?" for _ in _FIELDS)
        with self._connection() as conn:
            existing = conn.execute(
                "SELECT * FROM forecasts WHERE symbol=? AND timeframe=? AND as_of=? AND model_version=?",
                (payload["symbol"], payload["timeframe"], payload["as_of"], payload["model_version"]),
            ).fetchone()
            if existing is not None:
                # target_bar_end is outcome metadata: it may be filled later.
                if any(existing[k] != payload[k] for k in _FIELDS if k != "target_bar_end"):
                    raise ValueError("issued forecasts are immutable")
                return
            conn.execute(
                f"INSERT INTO forecasts ({cols}, issued_at) VALUES ({params}, ?)",
                (*[payload[k] for k in _FIELDS], datetime.now(timezone.utc).isoformat()),
            )

    def record_outcome(self, symbol: str, as_of: str, model_version: str, *,
                       outcome_up: int, target_bar_end: str) -> None:
        if outcome_up not in (0, 1) or target_bar_end <= as_of:
            raise ValueError("invalid realized outcome or target date")
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id, outcome_up, target_bar_end FROM forecasts WHERE symbol=? AND timeframe='daily' AND as_of=? AND model_version=?",
                (symbol.upper(), as_of, model_version),
            ).fetchone()
            if row is None:
                raise KeyError("forecast not found")
            if row["outcome_up"] is not None:
                if row["outcome_up"] != outcome_up or row["target_bar_end"] != target_bar_end:
                    raise ValueError("recorded outcome is immutable")
                return
            conn.execute("UPDATE forecasts SET outcome_up=?, target_bar_end=? WHERE id=?",
                         (outcome_up, target_bar_end, row["id"]))

    def reconcile(self, frames: dict[str, pd.DataFrame]) -> int:
        """Attach actual next-session outcomes; never infer from a later price.

        Only daily rows with the forecast's origin bar present are eligible.
        An unfinished current session cannot settle a forecast. Historical
        fixture replays remain visibly marked ``historical`` in the ledger.
        """
        import math
        from zoneinfo import ZoneInfo

        settled = 0
        for symbol, frame in frames.items():
            symbol = symbol.strip().upper()
            if frame.empty:
                continue
            dates = pd.DatetimeIndex(pd.to_datetime(frame.index))
            local_dates = [date.date() for date in dates]
            if len(set(local_dates)) != len(local_dates) or not dates.is_monotonic_increasing:
                raise ValueError(f"{symbol}: expected unique ascending daily bars")
            close_col = next((c for c in frame.columns if str(c).lower() == "close"), None)
            if close_col is None:
                raise ValueError(f"{symbol}: missing close")
            for record in self.history(symbol, limit=100):
                if record["outcome_up"] is not None or record["no_call_reason"]:
                    continue
                tz = ZoneInfo("Australia/Sydney" if record["market"] == "AU" else "America/New_York")
                now = datetime.now(tz)
                origin_date = pd.Timestamp(record["as_of"]).date()
                if origin_date not in local_dates:
                    continue
                index = local_dates.index(origin_date)
                if index + 1 >= len(local_dates):
                    continue
                target_date = local_dates[index + 1]
                if target_date > now.date() or (target_date == now.date() and (now.hour, now.minute) < (16, 30)):
                    continue
                origin_close, target_close = float(frame[close_col].iloc[index]), float(frame[close_col].iloc[index + 1])
                if not all(math.isfinite(v) and v > 0 for v in (origin_close, target_close)):
                    continue
                target_end = pd.Timestamp(dates[index + 1]).isoformat()
                self.record_outcome(symbol, record["as_of"], record["model_version"],
                                    outcome_up=int(target_close > origin_close), target_bar_end=target_end)
                settled += 1
        return settled

    # The forecast that counts for an origin is the first one *issued* for it.
    # A model retrained later may write a row for the same past `as_of` (its
    # version is part of the unique key), and ordering by id would then serve
    # a probability that did not exist at the time as if it had -- hindsight
    # presented as a forecast. Later rows for an origin are kept, as backfills,
    # but never chosen here.
    _FIRST_ISSUED = (
        "SELECT * FROM forecasts f WHERE f.symbol = ? AND f.id = ("
        " SELECT g.id FROM forecasts g WHERE g.symbol = f.symbol AND g.timeframe = f.timeframe"
        " AND g.as_of = f.as_of ORDER BY g.issued_at, g.id LIMIT 1)"
        " ORDER BY f.as_of DESC LIMIT ?"
    )

    def latest(self, symbol: str) -> dict | None:
        rows = self.history(symbol, limit=1)
        return rows[0] if rows else None

    def history(self, symbol: str, *, limit: int = 30) -> list[dict]:
        """One row per origin date -- the first forecast issued for it -- newest first."""
        with self._connection() as conn:
            rows = conn.execute(self._FIRST_ISSUED,
                                (symbol.strip().upper(), max(1, min(limit, 100)))).fetchall()
            return [dict(row) for row in rows]

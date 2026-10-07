"""Daily IV, realised vol and put/call positioning, per underlying, stored.

**What this answers that the overview cannot.** The overview gives today's
IV with moomoo's own rank and percentile; it cannot say whether this
stock's options usually *overprice* the move, or how today's IV-over-realised
spread compares with its own past. Both need the history, and moomoo serves
about three years of it -- so nothing here has to be accumulated slowly; a
first fetch fills it and daily fetches keep it current.

**The volatility risk premium is measured, not assumed.** IV on day t is the
market's price for the next ~21 sessions of movement; `hv30` on day t+21 is
what those 21 sessions actually delivered (the feed's "30-day" figure is a
21-session window -- see `underlying_history`). So `iv[t] - hv30[t+21]` is
how much that day's options overcharged, and its median over a year is the
habitual premium. Index options famously run positive; single names vary,
and around earnings it can flip.

**Stored beside the chain archive, but not backed up like it.** The chain
archive is irreplaceable -- a mark not taken on the day is gone. This series
is re-servable from the broker for three years, so it is a cache with a
long memory, and losing the file costs one refetch.
"""

from __future__ import annotations

import datetime as dt
import math
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from market_lab.options.marks_db import DEFAULT_DB_PATH

# One trading year, and the shortest history worth ranking against.
YEAR = 252
MIN_RANKED = 60
# hv30 is a 21-session window, so the realised move IV was pricing on day t
# is hv30 on day t+21.
FORWARD = 21
# How far back a refresh re-reads past the last stored session: OI arrives a
# day late and the newest session's IV is a mark until the close settles.
OVERLAP_DAYS = 10
# Where a first fetch starts. The feed returns what it has (~3 years).
EARLIEST = "2020-01-01"

COLUMNS = ("session", "iv", "hv30", "underlying_price", "call_volume", "put_volume", "call_oi", "put_oi")

SCHEMA = """
CREATE TABLE IF NOT EXISTS underlying_daily (
    symbol TEXT NOT NULL,
    session TEXT NOT NULL,
    iv REAL, hv30 REAL, underlying_price REAL,
    call_volume REAL, put_volume REAL, call_oi REAL, put_oi REAL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, session)
)
"""


class VolHistoryStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def write(self, symbol: str, frame: pd.DataFrame) -> int:
        """Upsert sessions. A later fetch of the same session replaces it."""
        if frame.empty:
            return 0
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()

        def clean(v):
            return None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)

        rows = [
            (symbol, r["session"], *(clean(r.get(c)) for c in COLUMNS[1:]), stamp)
            for r in frame.to_dict("records")
        ]
        with self._conn() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO underlying_daily(symbol, session, iv, hv30, underlying_price,"
                " call_volume, put_volume, call_oi, put_oi, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def read(self, symbol: str) -> pd.DataFrame:
        with self._conn() as conn:
            frame = pd.read_sql_query(
                f"SELECT {', '.join(COLUMNS)} FROM underlying_daily WHERE symbol = ? ORDER BY session",
                conn, params=(symbol,),
            )
        return frame

    def last_session(self, symbol: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute("SELECT MAX(session) FROM underlying_daily WHERE symbol = ?", (symbol,)).fetchone()
        return row[0]

    def symbols(self) -> list[dict]:
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT symbol, MIN(session) AS first, MAX(session) AS last, COUNT(*) AS sessions"
                " FROM underlying_daily GROUP BY symbol ORDER BY symbol"
            ).fetchall()]


@dataclass
class UpdateResult:
    symbol: str
    fetched: int
    first: str | None
    last: str | None
    began: str


def update(ctx, store: VolHistoryStore, symbol: str, *, through: dt.date | None = None) -> UpdateResult:
    """Bring one symbol's history up to `through` (the last US session).

    Incremental: re-reads from OVERLAP_DAYS before the last stored session,
    so the late OI and the settled closing IV replace what was stored.
    """
    from market_lab.data.moomoo_options import underlying_history
    from market_lab.data.router import _to_futu_code, market_of
    from market_lab.data.us_sessions import last_session

    end = (through or last_session()).isoformat()
    last = store.last_session(symbol)
    begin = EARLIEST if last is None else (
        dt.date.fromisoformat(last) - dt.timedelta(days=OVERLAP_DAYS)).isoformat()
    frame = underlying_history(ctx, _to_futu_code(symbol, market_of(symbol)), begin, end)
    written = store.write(symbol, frame)
    return UpdateResult(symbol, written,
                        frame["session"].iloc[0] if written else None,
                        frame["session"].iloc[-1] if written else None, begin)


# ------------------------------------------------------------------ measures


def _pct_lower(series: pd.Series, value: float) -> float | None:
    """Share of observations strictly below `value`, 0-100 -- moomoo's 'percentile'."""
    s = series.dropna()
    if len(s) < MIN_RANKED or value is None or math.isnan(value):
        return None
    return round(float((s < value).mean() * 100), 1)


def _rank(series: pd.Series, value: float) -> float | None:
    """Position between the window's low and high, 0-100 -- moomoo's 'rank'."""
    s = series.dropna()
    if len(s) < MIN_RANKED or value is None or math.isnan(value):
        return None
    lo, hi = float(s.min()), float(s.max())
    return round((value - lo) / (hi - lo) * 100, 1) if hi > lo else None


def _f(v) -> float | None:
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 3)


def summarize(frame: pd.DataFrame) -> dict:
    """Every measure, from stored history alone. Pure.

    Windows are counted in sessions, not calendar days, and every ranked
    figure carries the number of sessions it was ranked against; below
    MIN_RANKED it is None rather than a percentile of a handful of days.
    """
    if frame.empty or frame["iv"].dropna().empty:
        return {"sessions": 0}
    f = frame.sort_values("session").reset_index(drop=True)
    year = f.tail(YEAR)
    last = f.iloc[-1]
    iv, hv = last["iv"], last["hv30"]
    spread_series = year["iv"] - year["hv30"]

    out: dict = {
        "sessions": len(f),
        "first_session": f["session"].iloc[0],
        "last_session": last["session"],
        "ranked_over": int(year["iv"].notna().sum()),
        "iv": _f(iv),
        "iv_rank": _rank(year["iv"], iv),
        "iv_percentile": _pct_lower(year["iv"], iv),
        "iv_change_5d": _f(iv - f["iv"].iloc[-6]) if len(f) > 5 else None,
        "iv_year_low": _f(year["iv"].min()),
        "iv_year_high": _f(year["iv"].max()),
        "hv30": _f(hv),
        "hv30_percentile": _pct_lower(year["hv30"], hv),
        "iv_minus_hv30": _f(iv - hv),
        "spread_percentile": _pct_lower(spread_series, iv - hv),
        "spread_median_year": _f(spread_series.median()),
    }

    # Volatility risk premium: what IV charged against what then happened.
    forward = f["hv30"].shift(-FORWARD)
    premium = (f["iv"] - forward).dropna()
    recent = premium.tail(YEAR)
    out["vrp"] = {
        "forward_sessions": FORWARD,
        "median_year": _f(recent.median()) if len(recent) >= MIN_RANKED else None,
        "share_overpriced_year": round(float((recent > 0).mean() * 100), 1) if len(recent) >= MIN_RANKED else None,
        "samples_year": int(len(recent)),
        "median_all": _f(premium.median()) if len(premium) >= MIN_RANKED else None,
        "samples_all": int(len(premium)),
        # The newest completed window: IV 21 sessions ago against what came.
        "latest": None if premium.empty else {
            "priced_on": f["session"].iloc[premium.index[-1]],
            "iv_then": _f(f["iv"].iloc[premium.index[-1]]),
            "realised": _f(forward.iloc[premium.index[-1]]),
            "premium": _f(premium.iloc[-1]),
        },
    }

    # Positioning. OI lags a day, so "now" is the newest session that has it.
    oi = f.dropna(subset=["call_oi", "put_oi"])
    oi = oi[oi["call_oi"] > 0]
    if not oi.empty:
        ratio = oi["put_oi"] / oi["call_oi"]
        out["put_call_oi"] = _f(ratio.iloc[-1])
        out["put_call_oi_session"] = oi["session"].iloc[-1]
        out["put_call_oi_percentile"] = _pct_lower(ratio.tail(YEAR), ratio.iloc[-1])
    vol = f.dropna(subset=["call_volume", "put_volume"]).tail(5)
    if not vol.empty and vol["call_volume"].sum() > 0:
        out["put_call_volume_5d"] = _f(vol["put_volume"].sum() / vol["call_volume"].sum())
    return out


def series(frame: pd.DataFrame, sessions: int = YEAR) -> list[dict]:
    """The chart's rows: IV, realised, and the realised that followed."""
    f = frame.sort_values("session").reset_index(drop=True)
    f = f.assign(realised_after=f["hv30"].shift(-FORWARD)).tail(sessions)
    keep = ["session", "iv", "hv30", "realised_after", "underlying_price"]
    return [{k: (r[k] if k == "session" else _f(r[k])) for k in keep} for r in f.to_dict("records")]


def is_current(store: VolHistoryStore, symbol: str, through: dt.date) -> bool:
    last = store.last_session(symbol)
    return last is not None and last >= through.isoformat()


def load(symbol: str, *, store: VolHistoryStore | None = None, ctx=None,
         through: dt.date | None = None) -> tuple[pd.DataFrame, str | None]:
    """Stored history for `symbol`, refreshed first when it is behind.

    Returns (frame, note). With no `ctx`, or when the refresh fails, the
    stored rows are served as they are and `note` says how old they are --
    a day-old IV history is still the right shape for every measure here.
    """
    from market_lab.data.us_sessions import last_session

    store = store or VolHistoryStore()
    through = through or last_session()
    note = None
    if ctx is not None and not is_current(store, symbol, through):
        try:
            update(ctx, store, symbol, through=through)
        except Exception as exc:
            last = store.last_session(symbol)
            note = (f"could not refresh ({exc}); stored through {last}" if last
                    else f"could not fetch volatility history: {exc}")
    return store.read(symbol), note

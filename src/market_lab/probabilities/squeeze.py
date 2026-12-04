"""Does short-squeeze "probability" mean anything? Measured, not asserted.

**Where this came from.** Two scripts circulated for scoring squeeze odds from
moomoo data. Both called their output a probability and neither was ever
compared with what happened next -- and both read `shortPercent` /
`daysToCover`, which the feed spells `short_percent` / `days_to_cover`, so
on live data they scored every US stock 0. The second one's formula (short
interest points + days-to-cover points, out of 100) is ported here as
`squeeze_score` with the right fields, and *measured*: for every
short-interest report on a universe of names, was there a squeeze-sized
run-up afterwards, and does the score -- or anything on top of it --
separate the reports that were followed by one from those that were not.

**No lookahead, which is easy to get wrong here.** A report is dated by its
*settlement* date, but FINRA publishes it about a week and a half later. An
observation is therefore taken at the close of the first session after
`knowable_at` (settlement + PUBLICATION_LAG business days, US federal
holidays skipped), never on the settlement date. Daily short volume for a
session is only used from the session after it.

**What "squeeze" means here** (the numbers are choices, named so they can be
argued with): the highest high in the RUNUP_SESSIONS sessions after entry is
at least RUNUP_THRESHOLD above the entry close. That counts a move a short
seller would feel, whether or not shorts were the cause -- the measure
cannot see why price rose, only that it did. The base rate (every report,
whatever its score) is printed beside every band for that reason: a band is
only interesting if it beats the base rate by more than its own noise.

**Volatility is the confounder, so the score is also measured within it.**
A +20% month is routine for a volatile small cap and rare for a megacap,
and heavily shorted names skew volatile: in the first trial GME cleared the
bar after 63 of 167 reports and BYND after 60 of 167, nearly all with no
squeeze in sight. A score that merely selects jumpy stocks would look
predictive on the raw table. Each observation therefore carries its
trailing VOL_SESSIONS-session realised volatility, and the score bands are
repeated inside each volatility band -- the comparison that can say whether
short interest adds anything once volatility is held roughly fixed.

**What it found** (measured 2026-10-12: 15,384 reports, 106 names, 2019-09 to
2026-08; "squeeze" = a high 20% above entry within 20 sessions; base rate 20.4%).
On its own the score looks predictive -- 11.9% / 15.6% / 29.9% / 33.9% across
the four bands. **Held at similar volatility, most of that disappears:**

| realised vol | 0-25 | 25-50 | 50-75 | 75-100 |
|---|---|---|---|---|
| < 40% | 3.9% | 4.1% | 4.2% | 7.4% (n=176) |
| 40-80% | 16.6% | 20.7% | 27.0% | 26.5% |
| >= 80% | 43.7% | 50.9% | 46.4% | 46.5% |

So the score mostly selects volatile stocks. It adds ~10 points in the middle
volatility band, a little (thinly) at low volatility, nothing at high. The same
pattern holds from 2023 on, so it is not the 2021 meme squeeze. The first
script's catalysts subtract rather than add: closing above the 20-day average
*lowers* the rate (18.3% vs 22.8% below), and elevated short volume changes
nothing. The panel and briefs therefore quote the within-volatility rate,
never the raw one.

**Two short measurements, kept apart** (see `data.moomoo_positioning`):
short interest is a share of float held short, twice a month; daily short
volume is the share of one session's *exchange-reported* volume that printed
short, ~10-20% for liquid names. The first script's "50% short volume"
threshold came from FINRA's consolidated figure and never fires on moomoo's,
so here short volume is read only against its own recent history.
"""

from __future__ import annotations

import datetime as dt
import math
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import logging

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

from market_lab.probabilities.db import DEFAULT_DB_PATH
from market_lab.probabilities.measure import MIN_MEANINGFUL_SAMPLE, wilson_lower_bound

PUBLICATION_LAG = 8          # business days, settlement -> FINRA publication (conservative)
RUNUP_SESSIONS = 20
MAX_ENTRY_LAG_DAYS = 7       # calendar days from publication to the entry session (holidays, a missing bar)
RUNUP_THRESHOLD = 0.20
SMA_SESSIONS = 20
SV_RECENT = 5                # sessions of short volume averaged for "now"
SV_BASELINE = 50             # sessions it is compared against
VOL_SESSIONS = 60            # trailing realised volatility at entry
# The period the measure is repeated on with the 2021 meme squeeze excluded,
# so a result that only exists because of January 2021 is visible as such.
RECENT_PERIOD_START = "2023-01-01"

logger = logging.getLogger(__name__)

_US_BDAY = pd.offsets.CustomBusinessDay(calendar=USFederalHolidayCalendar())


# -------------------------------------------------------------------- score


def squeeze_score(short_percent: float | None, days_to_cover: float | None) -> float | None:
    """The circulated heuristic, ported with the feed's real field names.

    Short interest earns up to 60 points (30 at 10%, 45 at 15%, 60 at 20%+),
    days to cover up to 40 (25 at 3 days, 40 at 5+). Continuous and
    monotone. It is a *score*: what it predicts is what `measure` finds.
    """
    if short_percent is None or days_to_cover is None:
        return None
    if (isinstance(short_percent, float) and math.isnan(short_percent)) or (
            isinstance(days_to_cover, float) and math.isnan(days_to_cover)):
        return None
    sp, dtc = float(short_percent), float(days_to_cover)
    if sp >= 20:
        si = 60.0
    elif sp >= 15:
        si = 45 + (sp - 15) * 3
    elif sp >= 10:
        si = 30 + (sp - 10) * 3
    else:
        si = max(sp, 0.0) / 10 * 30
    if dtc >= 5:
        d = 40.0
    elif dtc >= 3:
        d = 25 + (dtc - 3) * 7.5
    else:
        d = max(dtc, 0.0) / 3 * 25
    return round(min(max(si + d, 0.0), 100.0), 2)


def knowable_at(settlement: dt.date) -> dt.date:
    """The day a settlement-date report is published (after that day's close)."""
    return (pd.Timestamp(settlement) + PUBLICATION_LAG * _US_BDAY).date()


# -------------------------------------------------------------- observations


def observations(symbol: str, si: pd.DataFrame, bars: pd.DataFrame,
                 sv: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per short-interest report with its conditions and what followed.

    `si`: settlement (date str), short_percent, days_to_cover -- any order.
    `bars`: daily high/low/close indexed by session date.
    `sv`: session (date str), short_percent -- optional.

    Reports whose outcome window has not finished are left out: an unknown
    outcome is not a miss.
    """
    if si.empty or bars.empty:
        return pd.DataFrame()
    bars = bars.copy()
    bars.index = pd.to_datetime([pd.Timestamp(i).date() for i in bars.index])
    bars = bars[~bars.index.duplicated(keep="last")].sort_index()
    sessions = bars.index
    close, high, low = bars["close"].to_numpy(float), bars["high"].to_numpy(float), bars["low"].to_numpy(float)
    sma = bars["close"].rolling(SMA_SESSIONS).mean().to_numpy(float)
    rv = (np.log(bars["close"]).diff().rolling(VOL_SESSIONS).std() * np.sqrt(252)).to_numpy(float)

    svs = None
    if sv is not None and not sv.empty:
        svs = sv.assign(session=pd.to_datetime(sv["session"])).set_index("session")["short_percent"].sort_index()
        svs = svs[~svs.index.duplicated(keep="last")]

    si = si.assign(settlement=pd.to_datetime(si["settlement"])).sort_values("settlement").reset_index(drop=True)
    rows = []
    prev_sp = None
    for rec in si.itertuples(index=False):
        sp, dtc = rec.short_percent, rec.days_to_cover
        known = pd.Timestamp(knowable_at(rec.settlement.date()))
        # Published after the close on `known`, so the first tradable close is
        # the session after it.
        i = int(sessions.searchsorted(known, side="right"))
        change = None if prev_sp is None or pd.isna(sp) else float(sp - prev_sp)
        prev_sp = sp if not pd.isna(sp) else prev_sp
        if i >= len(sessions) or i + RUNUP_SESSIONS >= len(sessions) or pd.isna(sp):
            continue
        # The entry must follow publication closely. A report published
        # before the bars begin would otherwise "enter" on the first bar --
        # WOLF relisted after bankruptcy in 2025-09, and every 2019-2025 report
        # landed on that one day, 90 duplicate observations all scored as hits.
        if (sessions[i] - known).days > MAX_ENTRY_LAG_DAYS:
            continue
        entry = close[i]
        window = slice(i + 1, i + 1 + RUNUP_SESSIONS)
        runup = float(np.nanmax(high[window]) / entry - 1)
        row = {
            "symbol": symbol,
            "settlement": rec.settlement.date().isoformat(),
            "entry_date": sessions[i].date().isoformat(),
            "entry_close": float(entry),
            "short_percent": float(sp),
            "days_to_cover": None if pd.isna(dtc) else float(dtc),
            "score": squeeze_score(sp, dtc),
            "si_change": change,
            "above_sma": None if math.isnan(sma[i]) else bool(entry > sma[i]),
            "pct_above_sma": None if math.isnan(sma[i]) else float(entry / sma[i] - 1),
            "max_runup": runup,
            "fwd_return": float(close[i + RUNUP_SESSIONS] / entry - 1),
            "max_drawdown": float(np.nanmin(low[window]) / entry - 1),
            # Tolerance: 12/10 - 1 is 0.19999999999999996 in floating point,
            # and an exact +20% must count as +20%.
            "squeeze": runup >= RUNUP_THRESHOLD - 1e-9,
            "realised_vol": None if math.isnan(rv[i]) else float(rv[i]),
            "sv_ratio": None,
        }
        if svs is not None:
            # Strictly before the entry session: today's figure lands tonight.
            before = svs[svs.index < sessions[i]]
            if len(before) >= SV_RECENT + SV_BASELINE:
                recent = before.iloc[-SV_RECENT:].mean()
                base = before.iloc[-(SV_RECENT + SV_BASELINE):-SV_RECENT].median()
                row["sv_ratio"] = float(recent / base) if base else None
        rows.append(row)
    return pd.DataFrame(rows)


# ------------------------------------------------------------------- measure


def _band(value, edges: list[tuple[str, float, float]]) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    for label, lo, hi in edges:
        if lo <= value < hi:
            return label
    return None


INF = float("inf")
SCORE_BANDS = [("0-25", 0, 25), ("25-50", 25, 50), ("50-75", 50, 75), ("75-100", 75, INF)]
SI_BANDS = [("<5%", -INF, 5), ("5-10%", 5, 10), ("10-20%", 10, 20), (">=20%", 20, INF)]
DTC_BANDS = [("<3d", -INF, 3), ("3-5d", 3, 5), (">=5d", 5, INF)]
CHANGE_BANDS = [("falling", -INF, -0.5), ("flat", -0.5, 0.5), ("rising", 0.5, INF)]
VOL_BANDS = [("vol<40%", -INF, 0.40), ("vol 40-80%", 0.40, 0.80), ("vol>=80%", 0.80, INF)]
SV_BANDS = [("<0.9x", -INF, 0.9), ("0.9-1.1x", 0.9, 1.1), ("1.1-1.3x", 1.1, 1.3), (">=1.3x", 1.3, INF)]


def label(obs: pd.DataFrame) -> pd.DataFrame:
    """Every observation's band on each dimension."""
    o = obs.copy()
    o["score_band"] = o["score"].map(lambda v: _band(v, SCORE_BANDS))
    o["si_band"] = o["short_percent"].map(lambda v: _band(v, SI_BANDS))
    o["dtc_band"] = o["days_to_cover"].map(lambda v: _band(v, DTC_BANDS))
    o["change_band"] = o["si_change"].map(lambda v: _band(v, CHANGE_BANDS))
    o["sv_band"] = o["sv_ratio"].map(lambda v: _band(v, SV_BANDS))
    o["vol_band"] = o["realised_vol"].map(lambda v: _band(v, VOL_BANDS))
    o["score_within_vol"] = np.where(o["vol_band"].notna() & o["score_band"].notna(),
                                     o["vol_band"].fillna("") + " | score " + o["score_band"].fillna(""), None)
    o["trend"] = o["above_sma"].map(lambda v: None if v is None or pd.isna(v) else ("above SMA20" if v else "below SMA20"))
    # The first script's three catalysts plus the structural core, counted.
    o["conditions_met"] = (
        (o["short_percent"] >= 10).astype(int)
        + (o["days_to_cover"].fillna(0) >= 3).astype(int)
        + o["above_sma"].fillna(False).astype(bool).astype(int)
        + (o["sv_ratio"].fillna(0) >= 1.1).astype(int)
    ).astype(str) + " of 4"
    high = o["score"] >= 50
    o["score50_trend"] = np.where(high, "score>=50, " + o["trend"].fillna("?"), None)
    o["all_catalysts"] = np.where(
        high & o["above_sma"].fillna(False).astype(bool) & (o["sv_ratio"].fillna(0) >= 1.1),
        "score>=50 + above SMA20 + short volume >=1.1x", None)
    return o


DIMENSIONS = ("score_band", "vol_band", "score_within_vol", "si_band", "dtc_band", "change_band", "trend",
              "sv_band", "conditions_met", "score50_trend", "all_catalysts")


@dataclass
class BandStat:
    period: str
    dimension: str
    band: str
    n: int
    hits: int
    rate: float
    lb: float | None
    base_rate: float
    tickers: int
    mean_fwd_return: float
    median_runup: float
    thin: bool

    @property
    def beats_base(self) -> bool:
        """The band's *lower bound* clears the base rate -- more than noise."""
        return self.lb is not None and self.lb > self.base_rate


def measure(obs: pd.DataFrame, *, period: str = "all", since: str | None = None) -> list[BandStat]:
    if obs.empty:
        return []
    o = label(obs)
    if since:
        o = o[o["entry_date"] >= since]
    if o.empty:
        return []
    base = float(o["squeeze"].mean())
    out = [BandStat(period, "all", "every report", len(o), int(o["squeeze"].sum()), round(base, 4),
                    wilson_lower_bound(int(o["squeeze"].sum()), len(o)), round(base, 4),
                    o["symbol"].nunique(), round(float(o["fwd_return"].mean()), 4),
                    round(float(o["max_runup"].median()), 4), len(o) < MIN_MEANINGFUL_SAMPLE)]
    for dim in DIMENSIONS:
        for band, g in o.dropna(subset=[dim]).groupby(dim):
            hits = int(g["squeeze"].sum())
            out.append(BandStat(
                period, dim, str(band), len(g), hits, round(hits / len(g), 4),
                None if wilson_lower_bound(hits, len(g)) is None else round(wilson_lower_bound(hits, len(g)), 4),
                round(base, 4), g["symbol"].nunique(),
                round(float(g["fwd_return"].mean()), 4), round(float(g["max_runup"].median()), 4),
                len(g) < MIN_MEANINGFUL_SAMPLE,
            ))
    return out


# --------------------------------------------------------------------- store


class SqueezeStore:
    """Raw short histories (a cache -- re-fetchable) and measured rates.

    Lives in the probabilities database beside `setup_stats`.
    """

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS squeeze_si_raw (
                symbol TEXT NOT NULL, timestamp INTEGER NOT NULL, settlement TEXT NOT NULL,
                short_percent REAL, days_to_cover REAL, shares_short REAL, avg_daily_share_volume REAL,
                PRIMARY KEY (symbol, timestamp));
            CREATE TABLE IF NOT EXISTS squeeze_sv_raw (
                symbol TEXT NOT NULL, timestamp INTEGER NOT NULL, session TEXT NOT NULL, short_percent REAL,
                PRIMARY KEY (symbol, timestamp));
            CREATE TABLE IF NOT EXISTS squeeze_screen (
                screened_at TEXT NOT NULL, source TEXT NOT NULL, position INTEGER NOT NULL,
                symbol TEXT NOT NULL, name TEXT, price REAL, short_percent REAL, days_to_cover REAL,
                score REAL, change_5d REAL, report_date TEXT, capped_total INTEGER,
                PRIMARY KEY (screened_at, source, symbol));
            CREATE TABLE IF NOT EXISTS squeeze_stats (
                run_date TEXT NOT NULL, period TEXT NOT NULL, dimension TEXT NOT NULL, band TEXT NOT NULL,
                n INTEGER, hits INTEGER, rate REAL, lb REAL, base_rate REAL, tickers INTEGER,
                mean_fwd_return REAL, median_runup REAL, thin INTEGER, created_at TEXT NOT NULL,
                PRIMARY KEY (run_date, period, dimension, band));
            """)

    def _conn(self):
        return sqlite3.connect(self.db_path, timeout=15)

    def newest(self, table: str, symbol: str) -> int | None:
        with self._conn() as c:
            return c.execute(f"SELECT MAX(timestamp) FROM {table} WHERE symbol = ?", (symbol,)).fetchone()[0]

    def write_si(self, symbol: str, frame: pd.DataFrame) -> int:
        if frame.empty:
            return 0
        rows = [(symbol, int(r.timestamp), str(r.timestamp_str)[:10], _num(r.short_percent), _num(r.days_to_cover),
                 _num(r.shares_short), _num(r.avg_daily_share_volume)) for r in frame.itertuples(index=False)]
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO squeeze_si_raw VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        return len(rows)

    def write_sv(self, symbol: str, frame: pd.DataFrame) -> int:
        if frame.empty:
            return 0
        rows = [(symbol, int(r.timestamp), str(r.timestamp_str)[:10], _num(r.short_percent))
                for r in frame.itertuples(index=False)]
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO squeeze_sv_raw VALUES (?, ?, ?, ?)", rows)
        return len(rows)

    def si(self, symbol: str) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql_query("SELECT settlement, short_percent, days_to_cover FROM squeeze_si_raw"
                                     " WHERE symbol = ? ORDER BY settlement", c, params=(symbol,))

    def sv(self, symbol: str) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql_query("SELECT session, short_percent FROM squeeze_sv_raw"
                                     " WHERE symbol = ? ORDER BY session", c, params=(symbol,))

    def save_stats(self, run_date: str, stats: list[BandStat]) -> None:
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        with self._conn() as c:
            c.execute("DELETE FROM squeeze_stats WHERE run_date = ?", (run_date,))
            c.executemany(
                "INSERT INTO squeeze_stats VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(run_date, s.period, s.dimension, s.band, s.n, s.hits, s.rate, s.lb, s.base_rate, s.tickers,
                  s.mean_fwd_return, s.median_runup, int(s.thin), stamp) for s in stats])

    def save_screen(self, source: str, rows: list[dict]) -> str:
        stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with self._conn() as c:
            c.execute("DELETE FROM squeeze_screen WHERE source = ?", (source,))   # keep only the latest
            c.executemany(
                "INSERT INTO squeeze_screen VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(stamp, source, i + 1, r["symbol"], r.get("name"), r.get("price"), r.get("short_percent"),
                  r.get("days_to_cover"), r.get("score"), r.get("change_5d"), r.get("report_date"),
                  r.get("capped_total"))
                 for i, r in enumerate(rows)])
        return stamp

    def latest_screen(self, source: str) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql_query("SELECT * FROM squeeze_screen WHERE source = ? ORDER BY position", c,
                                     params=(source,))

    def delete_stats(self, run_date: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM squeeze_stats WHERE run_date = ?", (run_date,))

    def latest_stats(self) -> pd.DataFrame:
        with self._conn() as c:
            return pd.read_sql_query(
                "SELECT * FROM squeeze_stats WHERE run_date = (SELECT MAX(run_date) FROM squeeze_stats)", c)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


# --------------------------------------------------------------- lookup


def reading(short_percent: float | None, days_to_cover: float | None, *, above_sma: bool | None,
            sv_ratio: float | None, realised_vol: float | None = None,
            stats: pd.DataFrame | None = None, period: str = "all") -> dict:
    """Today's conditions and the measured rate of the band they fall in.

    For the panel and the brief: never a new number, only the measured one
    for the matching band, with its sample size and the base rate beside it.
    """
    score = squeeze_score(short_percent, days_to_cover)
    conditions = [
        {"name": "Short interest at least 10% of float", "met": short_percent is not None and short_percent >= 10,
         "value": short_percent, "display": None if short_percent is None else f"{short_percent:.1f}%"},
        {"name": "At least 3 days to cover", "met": days_to_cover is not None and days_to_cover >= 3,
         "value": days_to_cover, "display": None if days_to_cover is None else f"{days_to_cover:.1f} days"},
        {"name": "Close above its 20-day average", "met": bool(above_sma), "value": above_sma,
         "display": None if above_sma is None else ("above" if above_sma else "below")},
        {"name": "Short volume at least 1.1x its 50-session norm", "met": sv_ratio is not None and sv_ratio >= 1.1,
         "value": None if sv_ratio is None else round(sv_ratio, 2),
         "display": "not available" if sv_ratio is None else f"{sv_ratio:.2f}x"},
    ]
    vol_band = _band(realised_vol, VOL_BANDS)
    out = {"score": score, "score_band": _band(score, SCORE_BANDS), "conditions": conditions,
           "conditions_met": sum(c["met"] for c in conditions), "realised_vol": realised_vol,
           "vol_band": vol_band, "measured": None}
    if stats is None or stats.empty:
        return out
    s = stats[stats["period"] == period]

    def row(dimension, band):
        hit = s[(s["dimension"] == dimension) & (s["band"] == band)]
        return None if hit.empty else hit.iloc[0].to_dict()

    base = row("all", "every report")
    out["measured"] = {
        "run_date": str(s["run_date"].iloc[0]) if not s.empty else None,
        "definition": f"high at least {RUNUP_THRESHOLD:.0%} above entry within {RUNUP_SESSIONS} sessions",
        "base": base,
        "score_band": row("score_band", out["score_band"]) if out["score_band"] else None,
        "conditions_met": row("conditions_met", f"{out['conditions_met']} of 4"),
        # The fair comparison: the same score among names about as volatile.
        "vol_band": row("vol_band", vol_band) if vol_band else None,
        "score_within_vol": (row("score_within_vol", f"{vol_band} | score {out['score_band']}")
                             if vol_band and out["score_band"] else None),
    }
    return out


def live_reading(ctx, symbol: str, short_percent: float | None, days_to_cover: float | None) -> dict:
    """Today's reading for one US symbol: conditions from live data, rates from the table.

    Each live input degrades to None on its own -- a missing short-volume
    history leaves that condition unmet and says so, it does not sink the
    reading. The rates are read, never computed here.
    """
    from market_lab.data.moomoo_positioning import recent_short_volume
    from market_lab.data.router import _to_futu_code, get_ohlcv_with_timeout, market_of

    above_sma = realised_vol = sv_ratio = None
    try:
        df = get_ohlcv_with_timeout(symbol, ktype="daily", lookback_days=150, timeout_seconds=15)
        if df is not None and len(df) >= VOL_SESSIONS + 1:
            close = df["close"].astype(float)
            above_sma = bool(close.iloc[-1] > close.tail(SMA_SESSIONS).mean())
            realised_vol = float(np.log(close).diff().tail(VOL_SESSIONS).std() * np.sqrt(252))
    except Exception:
        pass
    try:
        sv = recent_short_volume(ctx, _to_futu_code(symbol, market_of(symbol)), SV_RECENT + SV_BASELINE)
        if len(sv) >= SV_RECENT + SV_BASELINE:
            pct = sv["short_percent"].astype(float)
            base = pct.iloc[-(SV_RECENT + SV_BASELINE):-SV_RECENT].median()
            sv_ratio = float(pct.iloc[-SV_RECENT:].mean() / base) if base else None
    except Exception:
        pass
    try:
        stats = SqueezeStore().latest_stats()
    except Exception:
        stats = None
    return reading(short_percent, days_to_cover, above_sma=above_sma, sv_ratio=sv_ratio,
                   realised_vol=realised_vol, stats=stats)


# -------------------------------------------------------------------- screen

# Preferred and depositary lines report absurd "short of float" ratios (over
# 1,000% on 2026-10-12) and are not what anyone means by a squeeze candidate.
NOT_COMMON = re.compile(r"\b(?:PFD|PREF|PREFERRED|DEP SHS|DEPOSITARY|WARRANT|WTS?|UNITS?|RIGHTS?|NOTES?)\b", re.I)
MIN_PRICE = 3.0


def common_stocks(ctx, page: pd.DataFrame) -> pd.DataFrame:
    """Rank rows that are common stock priced at least MIN_PRICE.

    moomoo's own `stock_type` decides ETF vs stock -- the rank is full of
    leveraged ETFs (KSA, MSTX, RKLX) whose "short interest" is not a squeeze
    setup. `get_stock_basicinfo` is served locally by OpenD and unbudgeted.
    """
    from moomoo import RET_OK, Market, SecurityType

    page = page[(pd.to_numeric(page["close_price"], errors="coerce") >= MIN_PRICE)
                & (pd.to_numeric(page["short_position_ratio"], errors="coerce") <= 100)
                & ~page["name"].astype(str).str.contains(NOT_COMMON)]
    if page.empty:
        return page
    ret, info = ctx.get_stock_basicinfo(Market.US, SecurityType.STOCK, code_list=list(page["security"]))
    if ret != RET_OK:
        raise RuntimeError(f"get_stock_basicinfo failed: {info}")
    return page[page["security"].isin(set(info.loc[info["stock_type"] == "STOCK", "code"]))]


def _rank_key(r: dict) -> tuple:
    """Score, then short interest, then days to cover.

    The tie-breaks matter more than they look: the score caps at 100 for any
    name with 20%+ short interest and 5+ days to cover, and on 2026-10-12
    that was 94 US common stocks -- a "top 25 by score" without a stated
    tie-break would be an arbitrary pick among them.
    """
    return (r["score"] if r["score"] is not None else -1, r["short_percent"] or 0, r["days_to_cover"] or 0)


def _si_points(short_percent: float) -> float:
    return squeeze_score(short_percent, 0.0)


def screen_market(ctx, k: int, *, max_pages: int = 60) -> list[dict]:
    """The k highest squeeze scores among US common stocks.

    Pages moomoo's short-selling rank by short-position ratio (identical to
    the latest settlement report -- checked name by name 2026-10-12) and
    stops once no name further down could reach the k-th score: the rank is
    sorted by short interest, and short-interest points plus the 40
    days-to-cover points bound what any later name can score.
    """
    from moomoo import RET_OK, Market, RankSortDir, ShortSellingSortField

    from market_lab.data.moomoo_limits import limiter

    pace = limiter("short_rank")
    found: list[dict] = []
    for page_no in range(max_pages):
        pace.acquire()
        ret, data = ctx.get_short_selling_rank(market=Market.US, sort_field=ShortSellingSortField.POSITION_RATIO,
                                               sort_dir=RankSortDir.DESCENDING, count=35, offset=page_no * 35)
        if ret != RET_OK:
            raise RuntimeError(f"get_short_selling_rank failed: {data}")
        _, page = data
        if page is None or page.empty:
            break
        lowest_ratio = float(pd.to_numeric(page["short_position_ratio"], errors="coerce").min())
        for r in common_stocks(ctx, page).itertuples(index=False):
            sp, dtc = float(r.short_position_ratio), float(r.days_to_cover)
            found.append({"symbol": r.security.split(".", 1)[1], "name": r.name, "price": float(r.close_price),
                          "short_percent": sp, "days_to_cover": dtc, "score": squeeze_score(sp, dtc),
                          "change_5d": _num(r.change_ratio_5d), "report_date": None})
        found.sort(key=_rank_key, reverse=True)
        # Past 20% short interest nothing further down can reach the cap, so
        # by then every capped name has been seen and the count is complete.
        if len(found) >= k and _si_points(lowest_ratio) + 40 < found[k - 1]["score"] and lowest_ratio < 20:
            break
    capped = sum(1 for r in found if r["score"] == 100)
    report_date = None
    if found:
        from market_lab.data.moomoo_positioning import short_interest

        # The rank carries no date; it matches the latest settlement report
        # name for name, so one lookup dates the whole screen.
        try:
            limiter("short").acquire()
            latest = short_interest(ctx, f"US.{found[0]['symbol']}", num=1)
            report_date = str(latest["timestamp_str"].iloc[0])[:10] if not latest.empty else None
        except Exception:
            pass
    for r in found:
        r["capped_total"], r["report_date"] = capped, report_date
    return found[:k]


def screen_symbols(ctx, symbols: list[str]) -> list[dict]:
    """Squeeze scores for a named list, one report each, highest first."""
    from market_lab.data.moomoo_positioning import short_interest
    from market_lab.data.router import _to_futu_code, market_of

    import time

    from market_lab.data.moomoo_limits import is_rate_limited, limiter

    out, skipped = [], []
    for s in symbols:
        if market_of(s) != "US":
            continue
        si = None
        for attempt in range(2):
            limiter("short").acquire()
            try:
                si = short_interest(ctx, _to_futu_code(s, "US"), num=1)
                break
            except Exception as exc:
                # The budget is per account, so another process (a measurement
                # run) can spend it under us; one refusal waits out the window
                # rather than silently dropping the ticker from the screen.
                if attempt or not is_rate_limited(exc):
                    break
                limiter("short").forget()
                time.sleep(31)
        if si is None:
            skipped.append(s)
            continue
        if si.empty:
            continue
        r = si.iloc[0]
        sp, dtc = _num(r["short_percent"]), _num(r["days_to_cover"])
        out.append({"symbol": s, "name": None, "price": _num(r.get("close_price")), "short_percent": sp,
                    "days_to_cover": dtc, "score": squeeze_score(sp, dtc), "change_5d": None,
                    "report_date": str(r.get("timestamp_str"))[:10]})
    if skipped:
        logger.warning("squeeze screen skipped %d symbols: %s", len(skipped), ", ".join(skipped))
    return sorted(out, key=_rank_key, reverse=True)


# ---------------------------------------------------------------- measurement


UNIVERSE_FILE = Path(__file__).resolve().parents[3] / "config" / "squeeze_universe.csv"


def load_universe(path: Path = UNIVERSE_FILE) -> list[str]:
    """The measurement universe (see scripts/build_squeeze_universe.py)."""
    import csv

    if not path.exists():
        return []
    with path.open() as fh:
        return [r["symbol"] for r in csv.DictReader(line for line in fh if not line.startswith("#"))]


def refresh_raw(store: SqueezeStore, ctx, symbol: str, *, volume: bool = True) -> tuple[int, int]:
    """Bring one name's cached short interest (and short volume) up to date."""
    from market_lab.data.moomoo_positioning import short_interest_history, short_volume_history

    code = f"US.{symbol}"
    n_si = store.write_si(symbol, short_interest_history(ctx, code, newer_than=store.newest("squeeze_si_raw", symbol)))
    n_sv = 0
    if volume:
        n_sv = store.write_sv(symbol, short_volume_history(ctx, code, newer_than=store.newest("squeeze_sv_raw", symbol)))
    return n_si, n_sv


def run_measurement(symbols: list[str], *, fetch: bool = True, volume: bool = True, run_date: str | None = None,
                    store: SqueezeStore | None = None, progress=None, should_stop=None) -> dict:
    """Refresh the cache, build every observation, measure, store `squeeze_stats`."""
    from market_lab.probabilities.stop_risk import daily_bars

    store = store or SqueezeStore()
    failures: list[str] = []
    if fetch:
        from moomoo import OpenQuoteContext

        from market_lab.data.gateway import quote_endpoint

        host, port = quote_endpoint()
        ctx = OpenQuoteContext(host=host, port=port)
        try:
            for i, s in enumerate(symbols, 1):
                if should_stop and should_stop():
                    break
                if progress:
                    progress(f"short history {s} ({i}/{len(symbols)})")
                try:
                    refresh_raw(store, ctx, s, volume=volume)
                except Exception as exc:
                    failures.append(f"{s}: {exc}")
        finally:
            ctx.close()

    frames = []
    for i, s in enumerate(symbols, 1):
        if should_stop and should_stop():
            break
        si = store.si(s)
        if si.empty:
            continue
        if progress:
            progress(f"observations {s} ({i}/{len(symbols)})")
        try:
            bars = daily_bars(s, start=(pd.Timestamp(si["settlement"].min()) - pd.Timedelta(days=90)).date().isoformat())
        except Exception as exc:
            failures.append(f"{s} bars: {exc}")
            continue
        if not bars.empty:
            frames.append(observations(s, si, bars, store.sv(s)))
    obs = pd.concat([f for f in frames if not f.empty], ignore_index=True) if frames else pd.DataFrame()
    if obs.empty:
        return {"observations": 0, "failures": failures}
    stats = measure(obs, period="all") + measure(obs, period=f"{RECENT_PERIOD_START[:4]}+", since=RECENT_PERIOD_START)
    run_date = run_date or dt.date.today().isoformat()
    store.save_stats(run_date, stats)
    return {"observations": len(obs), "names": int(obs["symbol"].nunique()), "run_date": run_date,
            "stats": stats, "frame": obs, "failures": failures}

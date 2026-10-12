"""How likely a short's stop is to be hit -- three ways, and which has earned trust.

The question `squeeze_intelligence.py` asked, answered without its defects
(see `squeeze_sim`). Three answers, side by side, never blended:

1. **History** -- how often this stock's own high reached the stop within
   the horizon, overall and from days in today's regime.
2. **Closed form** -- the probability a lognormal path with no drift touches
   the level (the reflection principle), at today's ATM implied vol
   (market-implied) and at 20-session realised vol.
3. **The regime simulation** (`squeeze_sim`), real-world and market-implied.

**Which to believe is measured, not argued.** `calibrate` walks forward
through each stock's history: at every STEP-th session it fits everything on
data up to that session only, predicts with every method -- and with every
simulation extension switched off one at a time -- and scores the prediction
against what then happened (Brier score; lower is better; skill is the
improvement over predicting the historical base rate). The live readout uses
the simulation variant that scored best, and says which method was best.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import sqlite3
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from market_lab.options.pricing import norm_cdf
from market_lab.probabilities import regimes as rg
from market_lab.probabilities import squeeze_sim as ss
from market_lab.probabilities.db import DEFAULT_DB_PATH
from market_lab.probabilities.measure import wilson_lower_bound

DEFAULT_STOP = 1.20
DEFAULT_SESSIONS = 5
STEP = 10                 # sessions between walk-forward predictions (outcomes do not overlap at 5)
MIN_FIT_HISTORY = 300     # sessions of bars before the first prediction
CAL_PATHS = 2_000
LIVE_PATHS = 20_000

VARIANTS: dict[str, ss.Flags] = {
    "full": ss.Flags(),
    "no_ohlc_days": ss.Flags(ohlc_days=False),
    "no_earnings": ss.Flags(earnings=False),
    "no_pooled_prior": ss.Flags(pooled_prior=False),
    "no_dirichlet": ss.Flags(dirichlet=False),
    "no_recency": ss.Flags(recency=False),
    "baseline": ss.Flags(ohlc_days=False, earnings=False, pooled_prior=False, dirichlet=False, recency=False),
}


# ------------------------------------------------------------------ history


def touched(bars: pd.DataFrame, *, stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS) -> pd.Series:
    """1.0 where a high within the next `sessions` reached close x stop; NaN where unknown yet."""
    h, c = bars["high"].to_numpy(float), bars["close"].to_numpy(float)
    out = np.full(len(c), np.nan)
    for i in range(len(c) - sessions):
        out[i] = float(h[i + 1:i + 1 + sessions].max() >= c[i] * stop)
    return pd.Series(out, index=bars.index)


def historical_touch(bars: pd.DataFrame, states: pd.Series, today: int | None, *, stop: float = DEFAULT_STOP,
                     sessions: int = DEFAULT_SESSIONS) -> dict:
    t = touched(bars, stop=stop, sessions=sessions)

    def rate(x: pd.Series) -> dict | None:
        x = x.dropna()
        if x.empty:
            return None
        hits = int(x.sum())
        return {"rate": hits / len(x), "n": len(x), "hits": hits, "lb": wilson_lower_bound(hits, len(x)),
                "from": str(x.index[0].date()), "to": str(x.index[-1].date())}

    return {"all": rate(t), "regime": None if today is None else rate(t[states.reindex(t.index) == today])}


# -------------------------------------------------------------- closed form


def touch_closed_form(stop: float, sigma_annual: float | None, sessions: int) -> float | None:
    """P(max of a driftless-in-price lognormal path >= stop x spot within the horizon).

    Reflection principle for Brownian motion with drift mu = -sigma^2/2 in log
    space (risk-neutral, r ~ 0). Continuous monitoring, so it is the
    analogue of an *intraday* touch, which is what the stop responds to.
    """
    if not sigma_annual or sigma_annual <= 0:
        return None
    if stop <= 1:
        return 1.0
    t = sessions / 252
    b = math.log(stop)
    mu = -0.5 * sigma_annual ** 2
    s = sigma_annual * math.sqrt(t)
    return float(norm_cdf((-b + mu * t) / s) + math.exp(2 * mu * b / sigma_annual ** 2) * norm_cdf((-b - mu * t) / s))


# ------------------------------------------------------------ pooled prior


class PooledPrior:
    """Transition counts pooled across a universe by squeeze-score band, by date.

    `probs(band, until, exclude=symbol)` returns row probabilities from every
    transition dated on or before `until`, leaving the stock itself out so its
    own counts are not counted twice (they enter the Dirichlet as evidence).
    """

    def __init__(self, transitions: pd.DataFrame):
        # columns: symbol, band, date, src, dst
        self.t = transitions.sort_values("date").reset_index(drop=True)
        self._cum: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for key, g in [("all", self.t)] + list(self.t.groupby("band")):
            self._cum[str(key)] = self._cumulate(g)
        self._own = {sym: self._cumulate(g) for sym, g in self.t.groupby("symbol")}
        self._own_band = {(sym, str(b)): self._cumulate(g) for (sym, b), g in self.t.groupby(["symbol", "band"])}

    @staticmethod
    def _cumulate(g: pd.DataFrame):
        onehot = np.zeros((len(g), 9))
        onehot[np.arange(len(g)), g["src"].to_numpy(int) * 3 + g["dst"].to_numpy(int)] = 1
        return g["date"].to_numpy("datetime64[ns]"), np.cumsum(onehot, axis=0)

    @staticmethod
    def _at(cum, until) -> np.ndarray:
        dates, sums = cum
        i = np.searchsorted(dates, np.datetime64(pd.Timestamp(until).tz_localize(None) if pd.Timestamp(until).tzinfo
                                                 else pd.Timestamp(until)), side="right")
        return sums[i - 1].reshape(3, 3) if i else np.zeros((3, 3))

    def counts(self, band: str | None, until, exclude: str | None = None) -> np.ndarray:
        key = band if band in self._cum else "all"
        c = self._at(self._cum[key], until)
        if exclude:
            own = self._own_band.get((exclude, key)) if key != "all" else self._own.get(exclude)
            if own is not None:
                c = c - self._at(own, until)
        return c

    def probs(self, band: str | None, until, exclude: str | None = None) -> np.ndarray | None:
        c = self.counts(band, until, exclude)
        if (c.sum(axis=1) == 0).any():
            return None
        return c / c.sum(axis=1, keepdims=True)

    def to_json(self, until) -> dict:
        return {k: self._at(v, until).tolist() for k, v in self._cum.items()}


def band_series(index: pd.DatetimeIndex, si: pd.DataFrame) -> pd.Series:
    """The squeeze-score band in force at each session: the latest report already published."""
    from market_lab.probabilities.squeeze import SCORE_BANDS, _band, knowable_at, squeeze_score

    out = pd.Series(None, index=index, dtype=object)
    if si is None or si.empty:
        return out
    rows = si.sort_values("settlement")
    known = [pd.Timestamp(knowable_at(pd.Timestamp(s).date())) for s in rows["settlement"]]
    bands = [_band(squeeze_score(a, b), SCORE_BANDS) for a, b in zip(rows["short_percent"], rows["days_to_cover"])]
    days = pd.DatetimeIndex([pd.Timestamp(d.date()) for d in index])
    pos = np.searchsorted(np.array(known, dtype="datetime64[ns]"), days.to_numpy("datetime64[ns]"), side="left") - 1
    out[:] = [bands[p] if p >= 0 else None for p in pos]
    return out


# --------------------------------------------------------------- calibrate


def _next_reaction_step(index: pd.DatetimeIndex, i: int, reactions: pd.DatetimeIndex, sessions: int) -> int | None:
    days = pd.DatetimeIndex([pd.Timestamp(d.date()) for d in index[i + 1:i + 1 + sessions]])
    for k, d in enumerate(days, 1):
        if d in reactions:
            return k
    return None


def calibrate(symbol: str, bars: pd.DataFrame, *, reports: pd.DataFrame | None = None,
              prior: PooledPrior | None = None, bands: pd.Series | None = None,
              iv: pd.Series | None = None, stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS,
              step: int = STEP, paths: int = CAL_PATHS, variants: dict[str, ss.Flags] | None = None) -> pd.DataFrame:
    """One row per prediction date: every method's probability and the outcome.

    Everything a prediction uses is cut at its date: regimes (no lookahead by
    construction), day pools and counts (`fit(until=)`), the pooled prior
    (`until=`, own ticker excluded), past earnings reactions, and the IV of
    that session. The report *schedule* inside the horizon is used, as it is
    published weeks ahead.
    """
    variants = variants or VARIANTS
    states = rg.classify(bars["close"])
    outcome = touched(bars, stop=stop, sessions=sessions)
    rv = rg.realised_vol(bars["close"])
    reactions = ss.reaction_sessions(bars.index, reports) if reports is not None else pd.DatetimeIndex([])
    rows = []
    for i in range(MIN_FIT_HISTORY, len(bars) - sessions, step):
        d = bars.index[i]
        if np.isnan(states.iloc[i]) or np.isnan(outcome.iloc[i]):
            continue
        past = outcome.iloc[: i - sessions + 1].dropna()
        past_states = states.iloc[: i - sessions + 1]
        row = {"symbol": symbol, "date": d, "regime": int(states.iloc[i]), "outcome": outcome.iloc[i],
               "hist_all": float(past.mean()) if len(past) else np.nan}
        same = past[past_states.reindex(past.index) == states.iloc[i]]
        row["hist_regime"] = float(same.mean()) if len(same) >= 20 else row["hist_all"]
        row["cf_realised"] = touch_closed_form(stop, float(rv.iloc[i]), sessions) if not np.isnan(rv.iloc[i]) else np.nan
        row["cf_iv"] = np.nan
        if iv is not None:
            v = iv.reindex([pd.Timestamp(d.date())]).iloc[0] if len(iv) else np.nan
            if v == v and v:
                row["cf_iv"] = touch_closed_form(stop, float(v), sessions)
        band = bands.iloc[i] if bands is not None else None
        p = prior.probs(band, d, exclude=symbol) if prior is not None else None
        past_reports = reports[pd.to_datetime(reports["when"]) < d] if reports is not None and len(reports) else None
        try:
            model = ss.fit(bars.iloc[: i + 1], states=states.iloc[: i + 1], prior=p, reports=past_reports)
        except ValueError:
            continue
        estep = _next_reaction_step(bars.index, i, reactions, sessions)
        row["earnings_in_window"] = estep is not None
        for name, flags in variants.items():
            sim = ss.simulate(model, sessions=sessions, paths=paths, flags=flags, earnings_step=estep, seed=i)
            row[f"sim_{name}"] = float((sim.high >= stop).any(axis=0).mean())
        rows.append(row)
    return pd.DataFrame(rows)


REFERENCE = "hist_all"      # the paired comparison's yardstick: the stock's own base rate to date
BOOTSTRAPS = 1000


def score(predictions: pd.DataFrame, *, methods: list[str] | None = None, seed: int = 0) -> pd.DataFrame:
    """Brier per method on a **common sample**, with a paired interval against history.

    Brier scores are only comparable on the same rows: a method that exists
    only where implied vol is stored is scored on calmer names with a lower
    base rate, and would "win" for that alone. So every method here is scored
    on the rows where all of `methods` have a prediction.

    `delta` is the method's Brier minus the reference's on the same rows
    (negative = better), with a 95% interval from resampling *tickers* --
    predictions within one stock are not independent.
    """
    if predictions.empty:
        return pd.DataFrame()
    methods = methods or [c for c in predictions.columns if c.startswith(("hist_", "cf_", "sim_"))]
    rows_ok = predictions[methods].notna().all(axis=1)
    df = predictions[rows_ok]
    if df.empty:
        return pd.DataFrame()
    y = df["outcome"].astype(float).to_numpy()
    base = float(y.mean())
    clim = float(((base - y) ** 2).mean())
    symbols = df["symbol"].to_numpy()
    groups = {s: np.nonzero(symbols == s)[0] for s in np.unique(symbols)}
    names = list(groups)
    rng = np.random.default_rng(seed)
    draws = [np.concatenate([groups[names[j]] for j in rng.integers(0, len(names), len(names))])
             for _ in range(BOOTSTRAPS)]
    sq = {m: (df[m].astype(float).to_numpy() - y) ** 2 for m in methods}
    ref = sq.get(REFERENCE)
    out = []
    for m in methods:
        p = df[m].astype(float)
        brier = float(sq[m].mean())
        bins = pd.cut(p, [-1e-9, 0.02, 0.05, 0.1, 0.2, 0.4, 1.0])
        rel = [{"bin": str(b), "n": int(len(g)), "predicted": float(g.mean()), "observed": float(y[p.index.get_indexer(g.index)].mean())}
               for b, g in p.groupby(bins, observed=True) if len(g)]
        row = {"method": m, "n": int(len(df)), "brier": brier, "clim_brier": clim,
               "skill": 1 - brier / clim if clim else None, "mean_predicted": float(p.mean()), "observed": base,
               "reliability": rel, "delta": None, "delta_lo": None, "delta_hi": None}
        if ref is not None and m != REFERENCE:
            diff = sq[m] - ref
            boot = np.array([diff[idx].mean() for idx in draws])
            row.update(delta=float(diff.mean()), delta_lo=float(np.percentile(boot, 2.5)),
                       delta_hi=float(np.percentile(boot, 97.5)))
        out.append(row)
    table = pd.DataFrame(out).sort_values("brier").reset_index(drop=True)
    table.attrs["base_rate"], table.attrs["clim_brier"], table.attrs["names"] = base, clim, len(names)
    return table


def beats_reference(row) -> bool:
    """Better than the stock's own history by more than the noise between tickers."""
    return row.get("delta_hi") is not None and row["delta_hi"] < 0


def score_scopes(predictions: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The scopes stored: every method available everywhere, and the IV subset."""
    everywhere = [c for c in predictions.columns if c.startswith(("hist_", "sim_")) or c == "cf_realised"]
    scopes = {"all": score(predictions, methods=everywhere)}
    if "cf_iv" in predictions and predictions["cf_iv"].notna().any():
        scopes["with_iv"] = score(predictions, methods=everywhere + ["cf_iv"])
    for k, name in enumerate(rg.NAMES):
        part = predictions[predictions["regime"] == k]
        if len(part):
            scopes[f"regime:{name}"] = score(part, methods=everywhere)
    part = predictions[predictions["earnings_in_window"].astype(bool)]
    if len(part):
        scopes["earnings_in_window"] = score(part, methods=everywhere)
    return scopes


# ------------------------------------------------------------------- store


class StopRiskStore:
    def __init__(self, db_path: str | Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS stop_risk_calibration (
                run_date TEXT NOT NULL, scope TEXT NOT NULL, method TEXT NOT NULL,
                n INTEGER, brier REAL, clim_brier REAL, skill REAL, mean_predicted REAL, observed REAL,
                reliability TEXT, delta REAL, delta_lo REAL, delta_hi REAL,
                PRIMARY KEY (run_date, scope, method));
            CREATE TABLE IF NOT EXISTS regime_pool_counts (
                run_date TEXT NOT NULL, band TEXT NOT NULL, counts TEXT NOT NULL,
                PRIMARY KEY (run_date, band));
            CREATE TABLE IF NOT EXISTS stop_risk_readings (
                symbol TEXT NOT NULL, stop REAL NOT NULL, sessions INTEGER NOT NULL, borrow_bps REAL NOT NULL,
                as_of TEXT NOT NULL, computed_at TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY (symbol, stop, sessions, borrow_bps, as_of));
            """)

    def _conn(self):
        return sqlite3.connect(self.db_path, timeout=15)

    def save_calibration(self, run_date: str, scope: str, scored: pd.DataFrame) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM stop_risk_calibration WHERE run_date = ? AND scope = ?", (run_date, scope))
            c.executemany("INSERT INTO stop_risk_calibration VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          [(run_date, scope, r.method, int(r.n), r.brier, r.clim_brier, r.skill, r.mean_predicted,
                            r.observed, json.dumps(r.reliability), r.delta, r.delta_lo, r.delta_hi)
                           for r in scored.itertuples(index=False)])

    def latest_calibration(self, scope: str = "all") -> pd.DataFrame:
        with self._conn() as c:
            df = pd.read_sql_query(
                "SELECT * FROM stop_risk_calibration WHERE scope = ? AND run_date ="
                " (SELECT MAX(run_date) FROM stop_risk_calibration)", c, params=(scope,))
        if not df.empty:
            df["reliability"] = df["reliability"].map(json.loads)
        return df.sort_values("brier") if not df.empty else df

    def delete_run(self, run_date: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM stop_risk_calibration WHERE run_date = ?", (run_date,))
            c.execute("DELETE FROM regime_pool_counts WHERE run_date = ?", (run_date,))

    def save_pool_counts(self, run_date: str, counts: dict) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM regime_pool_counts WHERE run_date = ?", (run_date,))
            c.executemany("INSERT INTO regime_pool_counts VALUES (?, ?, ?)",
                          [(run_date, k, json.dumps(v)) for k, v in counts.items()])

    def latest_pool_counts(self) -> dict[str, np.ndarray]:
        with self._conn() as c:
            rows = c.execute("SELECT band, counts FROM regime_pool_counts WHERE run_date ="
                             " (SELECT MAX(run_date) FROM regime_pool_counts)").fetchall()
        return {b: np.array(json.loads(v)) for b, v in rows}

    def get_reading(self, symbol: str, stop: float, sessions: int, borrow_bps: float, as_of: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT payload FROM stop_risk_readings WHERE symbol = ? AND stop = ? AND sessions = ?"
                            " AND borrow_bps = ? AND as_of = ?", (symbol, stop, sessions, borrow_bps, as_of)).fetchone()
        return json.loads(row[0]) if row else None

    def put_reading(self, symbol: str, stop: float, sessions: int, borrow_bps: float, as_of: str, payload: dict) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO stop_risk_readings VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (symbol, stop, sessions, borrow_bps, as_of,
                       dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), json.dumps(payload)))

    def latest_readings(self, symbols: list[str], stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS,
                        borrow_bps: float = 0.0) -> dict[str, dict]:
        if not symbols:
            return {}
        with self._conn() as c:
            rows = c.execute(
                f"SELECT symbol, payload FROM stop_risk_readings r WHERE stop = ? AND sessions = ? AND borrow_bps = ?"
                f" AND symbol IN ({','.join('?' * len(symbols))}) AND as_of = (SELECT MAX(as_of) FROM"
                " stop_risk_readings x WHERE x.symbol = r.symbol AND x.stop = r.stop AND x.sessions = r.sessions"
                " AND x.borrow_bps = r.borrow_bps)", (stop, sessions, borrow_bps, *symbols)).fetchall()
        return {s: json.loads(p) for s, p in rows}


def chosen_variant(store: StopRiskStore | None = None) -> tuple[str, ss.Flags]:
    """The simulation variant with the best walk-forward Brier score (full when unmeasured)."""
    cal = (store or StopRiskStore()).latest_calibration()
    sims = cal[cal["method"].str.startswith("sim_")] if not cal.empty else cal
    if sims.empty:
        return "full", VARIANTS["full"]
    name = sims.iloc[0]["method"].removeprefix("sim_")
    return name, VARIANTS.get(name, VARIANTS["full"])


# ------------------------------------------------------------- whole universe


def earnings_reports(symbol: str) -> pd.DataFrame:
    """Past and scheduled report times from yfinance (~12 years, with timing)."""
    import yfinance as yf

    try:
        e = yf.Ticker(symbol).get_earnings_dates(limit=60)
    except Exception:
        return pd.DataFrame(columns=["when"])
    return pd.DataFrame({"when": e.index}) if e is not None and len(e) else pd.DataFrame(columns=["when"])


def daily_bars(symbol: str, start: str = "2019-06-01") -> pd.DataFrame:
    """yfinance daily bars: OpenD's history quota counts distinct symbols per
    30 days, and a universe pass would spend it on behalf of the charts."""
    from market_lab.data.yfinance_source import fetch_ohlcv

    end = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    yf_symbol = symbol
    try:
        from market_lab.data.router import _to_yfinance_symbol, market_of

        yf_symbol = _to_yfinance_symbol(symbol, market_of(symbol))
    except Exception:
        pass
    # yfinance answers a throttled request with an empty frame rather than an
    # error -- four names came back with 0 sessions in a 109-name pass.
    import time

    for attempt in range(3):
        bars = fetch_ohlcv(yf_symbol, start, end, "1d")
        if bars is not None and not bars.empty:
            return bars
        time.sleep(2 + 3 * attempt)
    return bars


def run_calibration(symbols: list[str], *, run_date: str | None = None, store: StopRiskStore | None = None,
                    stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS, progress=None,
                    should_stop=None) -> dict:
    """The weekly measurement: pooled prior, walk-forward for every name, scores.

    Two passes. The first builds every name's regimes and dated transitions,
    each tagged with the squeeze-score band in force (from the cached short
    interest), into the pooled prior. The second walks forward through each
    name with that prior (own transitions excluded, cut at each date).
    """
    from market_lab.options.vol_history import VolHistoryStore
    from market_lab.probabilities.squeeze import SqueezeStore

    store = store or StopRiskStore()
    run_date = run_date or dt.date.today().isoformat()
    squeeze_store, vol_store = SqueezeStore(), VolHistoryStore()
    data, transitions, failures = {}, [], []
    for i, s in enumerate(symbols, 1):
        if should_stop and should_stop():
            break
        if progress:
            progress(f"history {s} ({i}/{len(symbols)})")
        try:
            bars = daily_bars(s)
        except Exception as exc:
            failures.append(f"{s}: {exc}")
            continue
        if len(bars) < MIN_FIT_HISTORY + sessions:
            failures.append(f"{s}: only {len(bars)} sessions")
            continue
        states = rg.classify(bars["close"])
        bands = band_series(bars.index, squeeze_store.si(s))
        tr = rg.dated_transitions(states)
        tr["symbol"] = s
        tr["band"] = bands.reindex(tr["date"]).fillna("unknown").to_numpy()
        tr["date"] = pd.to_datetime([pd.Timestamp(d.date()) for d in tr["date"]])
        transitions.append(tr)
        data[s] = (bars, bands)
    if not transitions:
        return {"predictions": 0, "failures": failures}
    prior = PooledPrior(pd.concat(transitions, ignore_index=True))
    store.save_pool_counts(run_date, prior.to_json(pd.Timestamp.today()))

    frames = []
    for i, (s, (bars, bands)) in enumerate(data.items(), 1):
        if should_stop and should_stop():
            break
        if progress:
            progress(f"walk-forward {s} ({i}/{len(data)})")
        iv = vol_store.read(s)
        iv_series = (pd.Series(iv["iv"].to_numpy() / 100, index=pd.to_datetime(iv["session"]))
                     if not iv.empty else None)
        try:
            frames.append(calibrate(s, bars, reports=earnings_reports(s), prior=prior, bands=bands, iv=iv_series,
                                    stop=stop, sessions=sessions))
        except Exception as exc:
            failures.append(f"{s}: {exc}")
    predictions = pd.concat([f for f in frames if not f.empty], ignore_index=True) if frames else pd.DataFrame()
    if predictions.empty:
        return {"predictions": 0, "failures": failures}
    scopes = score_scopes(predictions)
    for scope, table in scopes.items():
        if not table.empty:
            store.save_calibration(run_date, scope, table)
    overall = scopes["all"]
    return {"predictions": len(predictions), "names": predictions["symbol"].nunique(), "failures": failures,
            "best": overall.iloc[0]["method"], "scores": overall, "frame": predictions}


# ------------------------------------------------------------------ reading


def _future_reaction_step(last_session: pd.Timestamp, reports: pd.DataFrame, sessions: int) -> tuple[int | None, str | None]:
    """Which coming session (1-based) reacts to the next report, if inside the horizon."""
    from pandas.tseries.holiday import USFederalHolidayCalendar

    bday = pd.offsets.CustomBusinessDay(calendar=USFederalHolidayCalendar())
    future = pd.DatetimeIndex([pd.Timestamp(last_session.date()) + k * bday for k in range(1, sessions + 1)])
    if reports is None or reports.empty:
        return None, None
    upcoming = reports[pd.to_datetime(reports["when"]) > pd.Timestamp(last_session.date()).tz_localize("America/New_York")]
    if upcoming.empty:
        return None, None
    reacts = ss.reaction_sessions(future, upcoming)
    for k, d in enumerate(future, 1):
        if d in reacts:
            return k, str(d.date())
    nxt = pd.to_datetime(upcoming["when"]).min()
    return None, str(nxt.date())


def _verdict(store: StopRiskStore, regime_name: str, has_iv: bool) -> dict | None:
    """What validation found, in the scope that matches this stock.

    A stock with implied vol is judged among the names that had it (where
    the closed form at IV competes); one without, across everything.
    """
    scope = "with_iv" if has_iv else "all"
    cal = store.latest_calibration(scope)
    if cal.empty and scope != "all":
        scope, cal = "all", store.latest_calibration("all")
    if cal.empty:
        return None
    # NaN (the reference row has no delta) is not JSON: browsers' JSON.parse rejects it.
    rows = [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()}
            for r in cal.to_dict("records")]
    for r in rows:
        r["beats_history"] = beats_reference(r)
    best = rows[0]
    sims = [r for r in rows if r["method"].startswith("sim_")]
    chosen = sims[0]["method"] if sims else "sim_full"
    scoped = store.latest_calibration(f"regime:{regime_name}")
    return {
        "run_date": str(cal["run_date"].iloc[0]), "scope": scope,
        "best_method": best["method"], "best_skill": best["skill"], "best_beats_history": best["beats_history"],
        "chosen_variant": chosen.removeprefix("sim_"),
        "methods": [{k: r.get(k) for k in ("method", "n", "brier", "skill", "mean_predicted", "observed",
                                            "delta", "delta_lo", "delta_hi", "beats_history")} for r in rows],
        "best_in_regime": None if scoped.empty else scoped.iloc[0]["method"],
        "reliability": {r["method"]: r["reliability"] for r in rows if r["method"] in (best["method"], chosen)},
    }


def _short_interest(symbol: str, ctx=None) -> pd.DataFrame:
    """Cached reports for the band, else one live page (US only) when a context is given."""
    from market_lab.probabilities.squeeze import SqueezeStore

    si = SqueezeStore().si(symbol)
    if not si.empty or ctx is None:
        return si
    try:
        from market_lab.data.moomoo_positioning import short_interest
        from market_lab.data.router import _to_futu_code, market_of

        if market_of(symbol) != "US":
            return si
        live = short_interest(ctx, _to_futu_code(symbol, "US"), num=50)
        return live.rename(columns={"timestamp_str": "settlement"})[["settlement", "short_percent", "days_to_cover"]]
    except Exception:
        return si


def compute_reading(symbol: str, *, stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS,
                    borrow_bps: float = 0.0, bars: pd.DataFrame | None = None, reports: pd.DataFrame | None = None,
                    paths: int = LIVE_PATHS, store: StopRiskStore | None = None, ctx=None) -> dict:
    """Every method's answer for today, the strategies, and the verdict. Not cached."""
    from market_lab.options.vol_history import VolHistoryStore

    store = store or StopRiskStore()
    bars = daily_bars(symbol) if bars is None else bars
    if bars is None or len(bars) < rg.MIN_HISTORY + rg.VOL_WINDOW + 5:
        raise ValueError(f"not enough daily history for {symbol}")
    reports = earnings_reports(symbol) if reports is None else reports
    states = rg.classify(bars["close"])
    today = int(states.dropna().iloc[-1])
    band = band_series(bars.index[-1:], _short_interest(symbol, ctx)).iloc[-1]
    pools = store.latest_pool_counts()
    pool = pools.get(band) if band else None
    pool = pool if pool is not None else pools.get("all")
    prior = None
    if pool is not None and (np.asarray(pool).sum(axis=1) > 0).all():
        pool = np.asarray(pool, float)
        prior = pool / pool.sum(axis=1, keepdims=True)

    variant, flags = chosen_variant(store)
    past_reports = reports[pd.to_datetime(reports["when"]) <= pd.Timestamp(bars.index[-1])] if len(reports) else reports
    model = ss.fit(bars, states=states, prior=prior, reports=past_reports)
    estep, next_report = _future_reaction_step(bars.index[-1], reports, sessions)

    iv = None
    vh = VolHistoryStore().read(symbol)
    if vh.empty and ctx is not None:
        # Not in the volatility-history task's targets: fetch it now, as the
        # Options page does (cache-through, ~8 calls the first time).
        try:
            from market_lab.data.router import market_of
            from market_lab.options.vol_history import load

            if market_of(symbol) == "US":
                vh, _ = load(symbol, ctx=ctx)
        except Exception:
            pass
    if not vh.empty and vh["iv"].notna().any():
        iv = float(vh["iv"].dropna().iloc[-1]) / 100
    rv = float(rg.realised_vol(bars["close"]).iloc[-1])

    real = ss.simulate(model, sessions=sessions, paths=paths, flags=flags, earnings_step=estep, seed=1)
    out_real = ss.strategies(real, stop=stop, borrow_bps=borrow_bps)
    out_implied = None
    if iv:
        implied = ss.simulate(model, sessions=sessions, paths=paths, flags=flags, earnings_step=estep,
                              measure="implied", iv=iv, seed=1)
        out_implied = ss.strategies(implied, stop=stop, borrow_bps=borrow_bps)

    counts = model.counts
    return {
        "symbol": symbol, "as_of": str(bars.index[-1].date()), "close": float(bars["close"].iloc[-1]),
        "stop": stop, "sessions": sessions, "borrow_bps": borrow_bps,
        "regime": {"today": rg.NAMES[today], "counts": counts.tolist(),
                   "probabilities": np.nan_to_num(rg.probabilities(counts)).round(4).tolist(),
                   "prior": None if prior is None else prior.round(4).tolist(), "band": band,
                   "realised_vol": rv, "names": list(rg.NAMES)},
        "history": historical_touch(bars, states, today, stop=stop, sessions=sessions),
        "closed_form": {"iv": iv, "at_iv": touch_closed_form(stop, iv, sessions) if iv else None,
                        "at_realised": touch_closed_form(stop, rv, sessions)},
        "model": {"variant": variant, "flags": flags.as_dict(), "paths": paths,
                  "real": out_real, "implied": out_implied, "notes": list(dict.fromkeys(real.notes)),
                  "earnings_step": estep, "next_report": next_report, "earnings_pool": int(len(model.earnings)),
                  "implied_scale": None},
        "verdict": _verdict(store, rg.NAMES[today], has_iv=bool(iv)),
    }


FRESH_HOURS = 12


def reading(symbol: str, *, stop: float = DEFAULT_STOP, sessions: int = DEFAULT_SESSIONS, borrow_bps: float = 0.0,
            refresh: bool = False, store: StopRiskStore | None = None, ctx=None) -> dict:
    """Cached by (symbol, stop, sessions, borrow, last session): compute on a miss.

    A reading computed in the last FRESH_HOURS is served without touching the
    network -- the daily task computes after the US close, and nothing in it
    changes until the next session's bar exists.
    """
    store = store or StopRiskStore()
    if not refresh:
        recent = store.latest_readings([symbol], stop, sessions, borrow_bps).get(symbol)
        if recent and recent.get("_computed_at"):
            age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(recent["_computed_at"])
            if age < dt.timedelta(hours=FRESH_HOURS):
                return recent | {"cached": True}
    bars = daily_bars(symbol)
    if bars is None or bars.empty:
        raise ValueError(f"no daily bars for {symbol}")
    as_of = str(bars.index[-1].date())
    if not refresh:
        hit = store.get_reading(symbol, stop, sessions, borrow_bps, as_of)
        if hit:
            return hit | {"cached": True}
    payload = compute_reading(symbol, stop=stop, sessions=sessions, borrow_bps=borrow_bps, bars=bars, store=store,
                              ctx=ctx)
    payload["_computed_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    store.put_reading(symbol, stop, sessions, borrow_bps, as_of, payload)
    return payload | {"cached": False}

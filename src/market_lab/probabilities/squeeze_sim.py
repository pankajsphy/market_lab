"""What happens to a short with a stop over the next few sessions -- simulated.

Rebuilt from `squeeze_intelligence.py`'s Monte Carlo, which on GME gave a
0.0% chance of a +20% stop being hit within 5 sessions, against 3.08% in the
stock's own history (1.71% on closes). Its defects and what replaced each:

| original | here |
|---|---|
| daily sigma used as annual with dt=1/365 -- paths moved ~19x too little | days are resampled real days; no unit conversion exists to get wrong |
| every path starts "Quiet" | paths start in today's regime |
| regimes defined partly by the day's direction | volatility-only regimes (`regimes.py`) |
| Gaussian returns | whole historical days -- fat tails as they happened |
| stop checked on closes, filled *at* the stop | triggered on the day's high, filled at max(stop, open): a gap through the stop fills at the open |
| on trigger the path was reset to the stop and the gap booked as profit | one price path; the reversal goes long at the fill it actually got |
| hard-coded drifts (+40% / -50%) and vol multipliers (x3 / x2.5) | nothing hard-coded: days, transitions and earnings reactions are the stock's own |
| a 3x3 matrix from 21-33 observations used as exact | Dirichlet draws per path around the counts, with a prior pooled across ~110 names in the same squeeze-score band |
| no earnings, no borrow cost | the stock's own past earnings reactions on the next report; a borrow fee per day short |

**How a day is drawn, and why it is drawn that way.** Each historical session
is stored as four log moves -- the gap from the previous close to the open,
open to high, open to low, open to close -- and filed under the transition it
belongs to: (yesterday's regime, today's regime). A path in regime s picks
its next regime from its transition matrix, then draws a real day from that
(s, s') cell. Filing a day under its own regime alone would be circular in the
same way the original was: a large day is partly *why* the regime reads
stressed. A cell too thin to sample falls back to every day that arrived in
s', and the output says which cells did.

**Two measures, never mixed.** Real-world resamples the days as they were.
Market-implied scales every move so the daily variance matches today's ATM
implied volatility and removes the drift, as `options/probability.py` does in
closed form -- a statement about what option prices imply, not a forecast.

Each extension is a flag so the walk-forward validation can switch it off and
see whether it earned its place (`stop_risk.calibrate`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from market_lab.probabilities import regimes as rg

MIN_CELL = 15            # days a (from, to) cell needs before it is sampled on its own
MIN_STATE = 30           # days a destination regime needs before Gaussian fallback
MIN_EARNINGS = 4         # past reactions before an earnings pool is used
RECENCY_HALF_LIFE = 250  # sessions: a day a year old is drawn half as often as yesterday
PRIOR_STRENGTH = 20.0    # pseudo-observations the pooled prior contributes per row (alpha)
JEFFREYS = 0.5           # the uninformative prior when pooling is switched off


@dataclass(frozen=True)
class Flags:
    ohlc_days: bool = True       # resample whole days (else Gaussian close-to-close per regime)
    earnings: bool = True        # the stock's own earnings reactions on the report session
    pooled_prior: bool = True    # transition prior pooled across the squeeze-score band
    dirichlet: bool = True       # per-path matrices drawn around the counts
    recency: bool = True         # recent days drawn more often (half-life RECENCY_HALF_LIFE)

    def as_dict(self) -> dict:
        return {"ohlc_days": self.ohlc_days, "earnings": self.earnings, "pooled_prior": self.pooled_prior,
                "dirichlet": self.dirichlet, "recency": self.recency}


# --------------------------------------------------------------------- inputs


def day_moves(bars: pd.DataFrame) -> pd.DataFrame:
    """Each session's four log moves; the first session (no previous close) drops."""
    o, h, l, c = (bars[k].astype(float) for k in ("open", "high", "low", "close"))
    moves = pd.DataFrame({
        "gap": np.log(o / c.shift(1)),
        "high": np.log(h / o).clip(lower=0),
        "low": np.log(l / o).clip(upper=0),
        "close": np.log(c / o),
    }, index=bars.index)
    return moves.replace([np.inf, -np.inf], np.nan).dropna()


def reaction_sessions(index: pd.DatetimeIndex, reports: pd.DataFrame) -> pd.DatetimeIndex:
    """The session that first trades on each report.

    `reports`: column `when` (tz-aware timestamps). Before 12:00 New York is
    taken as pre-market (that session reacts); later as after the close (the
    next session reacts) -- yfinance stamps 16:00 for after-close and 07:00
    or so for pre-market.
    """
    if reports is None or reports.empty:
        return pd.DatetimeIndex([])
    days = pd.DatetimeIndex([pd.Timestamp(d).date() for d in index])
    out = []
    for when in pd.to_datetime(reports["when"]):
        local = when.tz_convert("America/New_York") if when.tzinfo else when
        day = pd.Timestamp(local.date())
        i = days.searchsorted(day, side="left" if local.hour < 12 else "right")
        if i < len(days):
            out.append(days[i])
    return pd.DatetimeIndex(sorted(set(out)))


@dataclass
class Model:
    """Everything a simulation needs, fitted from data up to one date."""

    counts: np.ndarray                      # ticker's own transition counts
    prior: np.ndarray | None                # pooled probabilities for its band, or None
    cells: dict[tuple[int, int], np.ndarray]
    arrivals: dict[int, np.ndarray]         # every day that arrived in a regime
    cell_ages: dict[tuple[int, int], np.ndarray]   # sessions before the fit date, per pooled day
    arrival_ages: dict[int, np.ndarray]
    earnings: np.ndarray                    # past earnings-reaction days
    state_sigma: dict[int, float]           # daily close-to-close sigma per regime (Gaussian mode)
    today: int
    notes: list[str] = field(default_factory=list)


def fit(bars: pd.DataFrame, *, states: pd.Series | None = None, prior: np.ndarray | None = None,
        reports: pd.DataFrame | None = None, until=None) -> Model:
    """Fit on bars up to `until` (inclusive) -- nothing later is used."""
    if until is not None:
        bars = bars[bars.index <= pd.Timestamp(until)]
    states = (rg.classify(bars["close"]) if states is None else states.reindex(bars.index))
    if states.dropna().empty:
        raise ValueError("not enough history to place the stock in a regime")
    moves = day_moves(bars)
    prev = states.shift(1).reindex(moves.index)
    cur = states.reindex(moves.index)
    known = prev.notna() & cur.notna()

    earn_days = reaction_sessions(bars.index, reports) if reports is not None else pd.DatetimeIndex([])
    # Compared as calendar dates: the bar index is exchange-tz-aware and the
    # reaction days are naive, and an aware/naive `isin` silently matches nothing.
    move_days = pd.DatetimeIndex([pd.Timestamp(d.date()) for d in moves.index])
    on_report = move_days.isin(earn_days) if len(earn_days) else np.zeros(len(moves), bool)
    regular = known & ~on_report
    arr = moves.to_numpy(float)

    age = np.arange(len(moves))[::-1].astype(float)
    masks = {(a, b): (regular & (prev == a) & (cur == b)).to_numpy()
             for a in range(rg.N_STATES) for b in range(rg.N_STATES)}
    arrival_masks = {b: (regular & (cur == b)).to_numpy() for b in range(rg.N_STATES)}
    cells = {k: arr[m] for k, m in masks.items()}
    arrivals = {b: arr[m] for b, m in arrival_masks.items()}
    cc = (moves["gap"] + moves["close"])
    sigma = {b: float(cc[(regular & (cur == b)).to_numpy()].std() or 0.02) for b in range(rg.N_STATES)}
    notes = []
    thin = [f"{rg.NAMES[a]}->{rg.NAMES[b]}" for (a, b), v in cells.items() if len(v) < MIN_CELL]
    if thin:
        notes.append(f"thin cells drawn from every day arriving in the same regime: {', '.join(thin)}")
    return Model(counts=rg.transition_counts(states), prior=prior, cells=cells, arrivals=arrivals,
                 cell_ages={k: age[m] for k, m in masks.items()},
                 arrival_ages={b: age[m] for b, m in arrival_masks.items()},
                 earnings=arr[on_report & known.to_numpy()] if len(earn_days) else np.empty((0, 4)),
                 state_sigma=sigma, today=int(states.dropna().iloc[-1]), notes=notes)


# ------------------------------------------------------------------ simulate


@dataclass
class Simulation:
    """Relative price paths (entry close = 1) and what drew them."""

    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    states: np.ndarray
    measure: str
    scale: float
    notes: list[str]


def _matrices(model: Model, flags: Flags, paths: int, rng) -> np.ndarray:
    prior = model.prior if (flags.pooled_prior and model.prior is not None) else None
    if prior is None or np.isnan(prior).any():
        alpha = np.full((rg.N_STATES, rg.N_STATES), JEFFREYS)
    else:
        alpha = PRIOR_STRENGTH * prior + 1e-3
    conc = model.counts + alpha
    if not flags.dirichlet:
        m = conc / conc.sum(axis=1, keepdims=True)
        return np.broadcast_to(m, (paths, rg.N_STATES, rg.N_STATES))
    g = rng.gamma(np.broadcast_to(conc, (paths, rg.N_STATES, rg.N_STATES)))
    return g / g.sum(axis=2, keepdims=True)


def _pick(size: int, ages: np.ndarray | None, n: int, rng) -> np.ndarray:
    """Indices into a pool, uniformly or weighted toward recent days."""
    if ages is None:
        return rng.integers(0, size, n)
    w = 0.5 ** (ages / RECENCY_HALF_LIFE)
    return np.searchsorted(np.cumsum(w) / w.sum(), rng.random(n)).clip(max=size - 1)


def _draw(model: Model, flags: Flags, src: np.ndarray, dst: np.ndarray, rng) -> tuple[np.ndarray, list[str]]:
    out = np.empty((len(src), 4))
    notes: list[str] = []
    for a in range(rg.N_STATES):
        for b in range(rg.N_STATES):
            idx = np.nonzero((src == a) & (dst == b))[0]
            if not len(idx):
                continue
            if flags.ohlc_days:
                pool, ages = model.cells[(a, b)], model.cell_ages[(a, b)]
                if len(pool) < MIN_CELL:
                    pool, ages = model.arrivals[b], model.arrival_ages[b]
                if len(pool) >= MIN_CELL:
                    out[idx] = pool[_pick(len(pool), ages if flags.recency else None, len(idx), rng)]
                    continue
                notes.append(f"{rg.NAMES[b]}: too few days ({len(pool)}); Gaussian used")
            # Gaussian close-to-close on the gap; open = close, so the day's
            # range is just the move (the bar is rebuilt from it below).
            out[idx] = 0.0
            out[idx, 0] = rng.standard_normal(len(idx)) * model.state_sigma[b]
    return out, notes


def simulate(model: Model, *, sessions: int = 5, paths: int = 20_000, flags: Flags = Flags(),
             earnings_step: int | None = None, measure: str = "real", iv: float | None = None,
             seed: int | None = 0) -> Simulation:
    """Paths of open/high/low/close relative to today's close.

    `earnings_step`: the session (1-based) that reacts to the next report, if
    inside the horizon. `iv`: annualised ATM implied vol for measure="implied".
    """
    rng = np.random.default_rng(seed)
    mats = _matrices(model, flags, paths, rng)
    state = np.full(paths, model.today)
    moves = np.empty((sessions, paths, 4))
    states = np.empty((sessions, paths), dtype=int)
    notes = list(model.notes)
    use_earnings = (flags.earnings and earnings_step is not None and 1 <= earnings_step <= sessions)
    if use_earnings and len(model.earnings) < MIN_EARNINGS:
        notes.append(f"only {len(model.earnings)} past earnings reactions; the report day is drawn like any other")
        use_earnings = False
    for k in range(sessions):
        cum = np.cumsum(mats[np.arange(paths), state], axis=1)
        nxt = (rng.random(paths)[:, None] > cum).sum(axis=1).clip(max=rg.N_STATES - 1)
        if use_earnings and k + 1 == earnings_step:
            moves[k] = model.earnings[rng.integers(0, len(model.earnings), paths)]
        else:
            moves[k], drawn_notes = _draw(model, flags, state, nxt, rng)
            notes.extend(n for n in drawn_notes if n not in notes)
        states[k], state = nxt, nxt

    scale = 1.0
    if measure == "implied":
        if not iv:
            raise ValueError("market-implied needs an implied volatility")
        cc = moves[:, :, 0] + moves[:, :, 3]
        target = iv / np.sqrt(252)
        scale = float(target / cc.std()) if cc.std() > 0 else 1.0
        moves = moves * scale
        # Risk-neutral: the expected close-to-close log move is -sigma^2/2.
        cc = moves[:, :, 0] + moves[:, :, 3]
        moves[:, :, 0] += (-0.5 * target ** 2) - cc.mean()

    o = np.empty((sessions, paths)); h = np.empty_like(o); lo = np.empty_like(o); c = np.empty_like(o)
    prev = np.ones(paths)
    for k in range(sessions):
        gap, up, down, oc = (moves[k, :, i] for i in range(4))
        o[k] = prev * np.exp(gap)
        h[k] = o[k] * np.exp(up)
        lo[k] = o[k] * np.exp(down)
        c[k] = o[k] * np.exp(oc)
        h[k] = np.maximum.reduce([h[k], o[k], c[k]])
        lo[k] = np.minimum.reduce([lo[k], o[k], c[k]])
        prev = c[k]
    return Simulation(o, h, lo, c, states, measure, scale, notes)


# ---------------------------------------------------------------- strategies

STRATEGIES = ("short_stop", "stop_and_reverse", "no_stop")
LABELS = {"short_stop": "Short with stop", "stop_and_reverse": "Stop and reverse", "no_stop": "Short, no stop"}


def _summary(pnl: np.ndarray) -> dict:
    q = np.percentile(pnl, [5, 25, 50, 75, 95])
    worst = np.sort(pnl)[: max(1, int(len(pnl) * 0.05))]
    return {"p5": float(q[0]), "p25": float(q[1]), "p50": float(q[2]), "p75": float(q[3]), "p95": float(q[4]),
            "mean": float(pnl.mean()), "cvar5": float(worst.mean())}


def _histogram(values: np.ndarray, bins: int = 40) -> dict:
    lo, hi = np.percentile(values, [0.5, 99.5])
    counts, edges = np.histogram(np.clip(values, lo, hi), bins=bins, range=(lo, hi) if hi > lo else None)
    return {"histogram": counts.tolist(), "histogram_edges": edges.round(4).tolist()}


def strategies(sim: Simulation, *, stop: float = 1.20, borrow_bps: float = 0.0) -> dict:
    """Each strategy on the same paths, as a fraction of the entry price.

    Short one unit at today's close (1.0). The stop triggers on the first
    day whose high reaches `stop`; it fills at max(stop, open) -- if the
    stock opened through the stop, that is where the cover happens. Stop
    and reverse then goes long at that same fill until the horizon close.
    Borrow accrues `borrow_bps` per day of the entry price while short.
    """
    sessions, paths = sim.close.shape
    touched_any = (sim.high >= stop)
    hit = touched_any.any(axis=0)
    first = np.where(hit, touched_any.argmax(axis=0), sessions)          # index of trigger day
    rows = np.arange(paths)
    fill = np.where(hit, np.maximum(stop, sim.open[np.minimum(first, sessions - 1), rows]), np.nan)
    final = sim.close[-1]
    fee = borrow_bps / 1e4
    days_short_stop = np.where(hit, first + 1, sessions)

    # A short that stopped out saw nothing worse than its fill: every high
    # before the trigger day was below the stop, or it would have triggered.
    mae_stop = np.where(hit, fill - 1, sim.high.max(axis=0) - 1)
    pnl = {
        "short_stop": np.where(hit, 1 - fill, 1 - final) - fee * days_short_stop,
        "stop_and_reverse": np.where(hit, (1 - fill) + (final - fill), 1 - final) - fee * days_short_stop,
        "no_stop": (1 - final) - fee * sessions,
    }
    mae = {"short_stop": mae_stop, "stop_and_reverse": mae_stop,
           "no_stop": sim.high.max(axis=0) - 1}
    out = {}
    times = first[hit] + 1
    for name in STRATEGIES:
        stopped = name != "no_stop"
        out[name] = {
            "label": LABELS[name],
            "touch": float(hit.mean()) if stopped else None,
            "time_to_stop": ({"median": float(np.median(times)), "p25": float(np.percentile(times, 25)),
                              "p75": float(np.percentile(times, 75))} if stopped and len(times) else None),
            "gap_fills": float((hit & (fill > stop + 1e-12)).sum() / max(hit.sum(), 1)) if stopped else None,
            "max_adverse": {"median": float(np.median(mae[name])), "p95": float(np.percentile(mae[name], 95))},
            "pnl": _summary(pnl[name]),
            # Drawn over the middle 99%: a few extreme paths would otherwise
            # stretch the axis until the bulk is one spike. The tails are in
            # `pnl` (p5, cvar5), not lost.
            **_histogram(pnl[name]),
        }
    out["touch"] = float(hit.mean())
    out["fan"] = {p: np.percentile(sim.close, p, axis=1).round(5).tolist() for p in (5, 25, 50, 75, 95)}
    out["high_fan"] = {p: np.percentile(sim.high, p, axis=1).round(5).tolist() for p in (50, 95)}
    return out

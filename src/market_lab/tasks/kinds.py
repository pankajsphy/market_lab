"""What a task can do.

cs_alerts has one task kind -- every task is an alert check whose behaviour
comes from a JSON plan. Here the four kinds run genuinely different code, so
each is a registry entry: a pydantic params model (which doubles as the
builder form's schema, via `/api/tasks/kinds`), a `run` function, a sentence
describing a configured instance, and a default schedule.

**Kinds never decide whether a run counts.** They return an outcome; the
service records it, applies alert transitions, and moves the task's state.
That keeps every kind free of storage and lifecycle concerns, and it keeps
the alert logic in one pure function (`transition`) that is tested on its
own rather than once per kind.

**A dry run is a real run, cut down.** Its purpose is to prove the
configuration works against live data before the task is enabled, so each
kind says what its dry run does: the archiver archives (idempotent per
session), the sweep measures one ticker under a throwaway label, the brief
writer writes one brief, the level watch evaluates without opening alerts.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, field_validator

# ------------------------------------------------------------------ contract


@dataclass
class RunContext:
    scheduled_for: dt.datetime
    mode: Literal["scheduled", "dry_run"]
    run_id: str
    should_stop: Callable[[], bool] = lambda: False
    progress: Callable[[str], None] = lambda _msg: None


@dataclass
class Outcome:
    # succeeded / failed / insufficient_data. "insufficient_data" is never
    # read as success: it is the run saying it could not decide.
    status: Literal["succeeded", "failed", "insufficient_data"]
    summary: str
    inputs: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    # Only alerting kinds set this. True/False is a decision; None is "no
    # decision", which must never resolve an open alert.
    breached: bool | None = None


@dataclass(frozen=True)
class Kind:
    name: str
    label: str
    summary: str
    params_model: type[BaseModel]
    run: Callable[[BaseModel, RunContext], Outcome]
    describe: Callable[[BaseModel], str]
    default_schedule: dict
    dry_run_note: str
    raises_alerts: bool = False


def _tickers(raw: list[str] | None) -> list[str] | None:
    if not raw:
        return None
    cleaned = [t.strip().upper() for t in raw if t and t.strip()]
    return cleaned or None


# ------------------------------------------------- refresh the option archive


class RefreshMarksParams(BaseModel):
    symbols: list[str] | None = Field(None, description="Empty for the watch file in config/option_watch.csv.")
    expiries: int | None = Field(None, ge=1, le=12, description="Expiries per symbol; empty for the watch file's own.")

    _norm = field_validator("symbols")(lambda cls, v: _tickers(v))


def _run_refresh_marks(params: RefreshMarksParams, ctx: RunContext) -> Outcome:
    from market_lab.options.archive import refresh
    from market_lab.options.marks_db import OptionMarksDB, export_parquet

    db = OptionMarksDB()
    result = refresh(params.symbols, params.expiries, db=db,
                     on_symbol=lambda s, n: ctx.progress(f"{s}: {n} contracts"))
    exported = [p.name for p in export_parquet(db)]
    payload = {**result.as_dict(), "exported": exported}
    if result.rows == 0:
        return Outcome("failed", "nothing archived -- " + ("; ".join(result.notes) or "no rows returned"),
                       inputs={"as_of": result.as_of}, result=payload)
    return Outcome(
        "succeeded",
        f"archived {result.rows} contracts across {len(result.by_symbol)} symbols for session {result.as_of}",
        inputs={"as_of": result.as_of}, result=payload,
    )


REFRESH_MARKS = Kind(
    name="refresh_option_marks",
    label="Refresh option-chain archive",
    summary="Record today's option chains for the watched symbols. A price not archived on the day cannot be recovered.",
    params_model=RefreshMarksParams,
    run=_run_refresh_marks,
    describe=lambda p: (f"Archive option chains for {', '.join(p.symbols)}" if p.symbols
                        else "Archive option chains for the watch file"),
    # The US close lands 06:00-08:00 Sydney depending on both countries' DST;
    # 09:00 clears the latest by an hour. Tue-Sat because a US Monday close
    # is a Sydney Tuesday morning.
    default_schedule={"type": "weekly_at", "time": "09:00", "tz": "Australia/Sydney", "weekdays": [1, 2, 3, 4, 5]},
    dry_run_note="Archives for real. Safe to repeat: the archive is keyed by (contract, session), so a second run overwrites rather than duplicates.",
)

# ---------------------------------------------------------- probability sweep


class SweepParams(BaseModel):
    horizons: list[Literal["swing", "intraday"]] = Field(default_factory=lambda: ["swing", "intraday"])
    variants: list[str] = Field(default_factory=lambda: ["raw"], description="raw plus any registered filter.")
    tickers: list[str] | None = Field(None, description="Empty for the whole watchlist.")
    limit: int | None = Field(None, ge=1, le=500)

    _norm = field_validator("tickers")(lambda cls, v: _tickers(v))


def _run_sweep(params: SweepParams, ctx: RunContext) -> Outcome:
    from market_lab.probabilities.db import ProbabilityDB
    from market_lab.probabilities.sweep import run_sweep

    db = ProbabilityDB()
    dry = ctx.mode == "dry_run"
    # A dry run proves the sweep works without writing a run anyone would
    # mistake for a measurement: one ticker, under a throwaway label that is
    # deleted afterwards.
    label = f"dry-run-{ctx.run_id[:8]}" if dry else None
    result = run_sweep(
        horizons=tuple(params.horizons), variants=tuple(params.variants),
        tickers=tuple(params.tickers) if params.tickers else None,
        limit=1 if dry else params.limit, run_date=label, db=db,
        on_progress=ctx.progress, should_stop=ctx.should_stop,
    )
    if dry:
        import sqlite3

        with sqlite3.connect(db.db_path) as conn:
            conn.execute("DELETE FROM setup_stats WHERE run_date = ?", (label,))

    payload = {"run_date": result.run_date, "measured": result.measured,
               "tickers": result.tickers, "failures": result.failures, "refused": result.refused}
    if result.refused:
        return Outcome("failed", f"refused to start: {result.refused}", result=payload)
    if result.measured == 0:
        return Outcome("failed", f"no measurements -- {len(result.failures)} fetches failed", result=payload)
    note = f"; {len(result.failures)} fetches failed" if result.failures else ""
    what = "dry run measured" if dry else "measured"
    return Outcome("succeeded", f"{what} {result.measured} setup rows over {result.tickers} tickers{note}",
                   inputs={"run_date": result.run_date}, result=payload)


SWEEP = Kind(
    name="probability_sweep",
    label="Rerun probability sweep",
    summary="Measure every setup on every watchlist ticker and store the win rates, Wilson bounds and expectancy.",
    params_model=SweepParams,
    run=_run_sweep,
    describe=lambda p: (f"Sweep {', '.join(p.horizons)} on {', '.join(p.tickers)}" if p.tickers
                        else f"Sweep {', '.join(p.horizons)} across the watchlist"
                        + (f" (first {p.limit})" if p.limit else "")),
    default_schedule={"type": "weekly_at", "time": "10:00", "tz": "Australia/Sydney", "weekdays": [5]},
    dry_run_note="Measures one ticker under a throwaway label, then deletes it -- nothing a later reader would mistake for a run.",
)

# -------------------------------------------------------- watchlist briefs


class BriefsParams(BaseModel):
    source: Literal["tickers", "held", "watchlist"] = "held"
    tickers: list[str] | None = Field(None, description="Used when source is 'tickers'.")
    limit: int = Field(8, ge=1, le=40, description="Each brief takes about a minute of the Claude CLI.")

    _norm = field_validator("tickers")(lambda cls, v: _tickers(v))


def _brief_targets(params: BriefsParams) -> list[str]:
    if params.source == "tickers":
        return params.tickers or []
    if params.source == "watchlist":
        from market_lab.watchlist import load_watchlist

        return [t.ticker for t in load_watchlist()]
    return held_tickers()


def held_tickers() -> list[str]:
    """Open, non-option positions across every owner, from the ledger alone.

    Not `portfolio_service.list_holdings`: that prices every holding with a
    live quote, which is the pattern that once tripped the 60-per-30s
    candlestick limit on the Options page. A scheduled job that only needs
    the ticker list has no reason to spend that budget.
    """
    from market_lab.portfolio import ledger
    from market_lab.portfolio.contracts import parse_option_symbol
    from market_lab.portfolio.db import PortfolioDB

    trades = PortfolioDB().list_trades(adjusted=True)
    if trades.empty:
        return []
    out: list[str] = []
    for _, part in trades.groupby("owner"):
        for position in ledger.compute_holdings(ledger.group_trades_by_ticker(part)):
            if position.status != "Open" or position.shares <= 0:
                continue
            # NFLX261002P69000 is a contract, not something to write a brief about.
            if parse_option_symbol(position.ticker.split(".", 1)[-1]) is not None:
                continue
            if position.ticker not in out:
                out.append(position.ticker)
    return out


def _run_briefs(params: BriefsParams, ctx: RunContext) -> Outcome:
    from market_lab.dashboard_api.claude_routes import write_brief

    targets = _brief_targets(params)[: (1 if ctx.mode == "dry_run" else params.limit)]
    if not targets:
        return Outcome("insufficient_data", f"no tickers to brief from source '{params.source}'")

    written, failed = [], []
    for symbol in targets:
        if ctx.should_stop():
            failed.append(f"{symbol}: stopped before it ran")
            continue
        ctx.progress(f"writing brief for {symbol}")
        brief = write_brief(symbol)
        if brief.saved:
            written.append({"symbol": symbol, "chars": len(brief.text),
                            "duration_ms": brief.duration_ms,
                            # The headline line is what a run list needs.
                            "title": next((ln.lstrip("# ").strip() for ln in brief.text.splitlines()
                                           if ln.startswith("# ")), "")})
        else:
            failed.append(f"{symbol}: {brief.error}")

    payload = {"written": written, "failed": failed, "targets": targets}
    if not written:
        return Outcome("failed", f"no briefs saved -- {failed[0] if failed else 'unknown'}", result=payload)
    note = f"; {len(failed)} failed" if failed else ""
    return Outcome("succeeded", f"wrote {len(written)} brief{'s' if len(written) != 1 else ''}{note}",
                   inputs={"targets": targets}, result=payload)


BRIEFS = Kind(
    name="watchlist_briefs",
    label="Write briefs for a watchlist",
    summary="Write the structured brief for a set of tickers and save each as research, so the next question starts from it.",
    params_model=BriefsParams,
    run=_run_briefs,
    describe=lambda p: (f"Brief {', '.join(p.tickers or [])}" if p.source == "tickers"
                        else f"Brief the {'held positions' if p.source == 'held' else 'watchlist'} (up to {p.limit})"),
    default_schedule={"type": "weekly_at", "time": "09:30", "tz": "Australia/Sydney", "weekdays": [1, 2, 3, 4, 5]},
    dry_run_note="Writes one brief, for the first ticker, and saves it as research.",
)

# ------------------------------------------------------------ swing plans


class SwingPlansParams(BaseModel):
    source: Literal["tickers", "held", "watchlist"] = "held"
    tickers: list[str] | None = Field(None, description="Used when source is 'tickers'.")
    limit: int = Field(10, ge=1, le=40, description="Each plan takes about a minute of the Claude CLI.")

    _norm = field_validator("tickers")(lambda cls, v: _tickers(v))


def swing_targets(params: SwingPlansParams) -> list[str]:
    """The tickers a run writes plans for, capped at `limit`. Also what the page's Refresh all uses."""
    return _brief_targets(BriefsParams(source=params.source, tickers=params.tickers))[: params.limit]


def _run_swing_plans(params: SwingPlansParams, ctx: RunContext) -> Outcome:
    from market_lab.dashboard_api.swing_routes import write_plan

    targets = swing_targets(params)[: (1 if ctx.mode == "dry_run" else None)]
    if not targets:
        return Outcome("insufficient_data", f"no tickers to plan from source '{params.source}'")

    written, failed = [], []
    for symbol in targets:
        if ctx.should_stop():
            failed.append(f"{symbol}: stopped before it ran")
            continue
        ctx.progress(f"writing swing plan for {symbol}")
        plan = write_plan(symbol)
        if plan.saved:
            written.append({"symbol": symbol, "plan_id": plan.plan_id, "title": plan.title,
                            "duration_ms": plan.duration_ms})
        else:
            failed.append(f"{symbol}: {plan.error}")

    payload = {"written": written, "failed": failed, "targets": targets}
    if not written:
        return Outcome("failed", f"no plans saved -- {failed[0] if failed else 'unknown'}", result=payload)
    note = f"; {len(failed)} failed" if failed else ""
    return Outcome("succeeded", f"wrote {len(written)} swing plan{'s' if len(written) != 1 else ''}{note}",
                   inputs={"targets": targets}, result=payload)


SWING_PLANS = Kind(
    name="swing_plans",
    label="Write daily swing plans",
    summary="Measure levels, ATR and trend for a set of tickers after the close, and have Claude write a "
            "swing plan for each -- shown on the Swing plans page.",
    params_model=SwingPlansParams,
    run=_run_swing_plans,
    describe=lambda p: (f"Swing plans for {', '.join(p.tickers or [])}" if p.source == "tickers"
                        else f"Swing plans for the {'held positions' if p.source == 'held' else 'watchlist'} "
                             f"(up to {p.limit})"),
    # After the ASX close (16:15) and its data settling; US names get the
    # session that closed that morning Sydney time.
    default_schedule={"type": "weekly_at", "time": "17:30", "tz": "Australia/Sydney", "weekdays": [0, 1, 2, 3, 4]},
    dry_run_note="Writes one plan, for the first ticker, and saves it to the Swing plans page.",
)

# ---------------------------------------------------- volatility history


class VolHistoryParams(BaseModel):
    symbols: list[str] | None = Field(
        None, description="Empty for every US ticker you hold, watch, or archive chains for.")

    _norm = field_validator("symbols")(lambda cls, v: _tickers(v))


def vol_history_targets(params: VolHistoryParams) -> list[str]:
    if params.symbols:
        return params.symbols
    from market_lab.data.router import market_of
    from market_lab.options.archive import load_watch
    from market_lab.watchlist import load_watchlist

    out: list[str] = []
    # Archive symbols first, then held, then watched: if a run is stopped part
    # way, the names with money or chains on them are the ones already done.
    for t in [s for s, _ in load_watch()] + held_tickers() + [t.ticker for t in load_watchlist()]:
        if market_of(t) == "US" and t not in out:
            out.append(t)
    return out


def _run_vol_history(params: VolHistoryParams, ctx: RunContext) -> Outcome:
    import time

    from moomoo import OpenQuoteContext

    from market_lab.options.vol_history import VolHistoryStore, update

    targets = vol_history_targets(params)[: (1 if ctx.mode == "dry_run" else None)]
    if not targets:
        return Outcome("insufficient_data", "no US tickers to record")

    store = VolHistoryStore()
    done, failed, no_options = [], [], []
    from market_lab.data.gateway import quote_endpoint

    host, port = quote_endpoint()
    quote = OpenQuoteContext(host=host, port=port)
    try:
        for i, symbol in enumerate(targets):
            if ctx.should_stop():
                failed.append(f"{symbol}: stopped before it ran")
                continue
            ctx.progress(f"{symbol} ({i + 1} of {len(targets)})")
            try:
                r = update(quote, store, symbol)
            except Exception as exc:
                failed.append(f"{symbol}: {exc}")
                continue
            if r.fetched == 0 and store.last_session(symbol) is None:
                no_options.append(symbol)
            else:
                done.append({"symbol": symbol, "fetched": r.fetched, "last": r.last})
            # The history endpoints share the quote budget with the charts.
            time.sleep(0.3)
    finally:
        quote.close()

    payload = {"done": done, "failed": failed, "no_options": no_options, "targets": targets}
    if not done:
        return Outcome("failed", f"nothing recorded -- {failed[0] if failed else 'no listed options'}",
                       result=payload)
    latest = max((d["last"] for d in done if d["last"]), default=None)
    note = f"; {len(failed)} failed" if failed else ""
    return Outcome("succeeded",
                   f"recorded volatility history for {len(done)} ticker{'s' if len(done) != 1 else ''}"
                   f" through {latest}{note}",
                   inputs={"targets": targets}, result=payload)


VOL_HISTORY = Kind(
    name="option_vol_history",
    label="Record volatility history",
    summary=("Store each US ticker's daily IV, 30-day realised volatility and put/call positioning, "
             "so briefs and the Options page can say whether premium is cheap against its own past."),
    params_model=VolHistoryParams,
    run=_run_vol_history,
    describe=lambda p: (f"Record volatility history for {', '.join(p.symbols)}" if p.symbols
                        else "Record volatility history for every held, watched and archived US ticker"),
    # Just after the chain archive, so both describe the same session.
    default_schedule={"type": "weekly_at", "time": "09:15", "tz": "Australia/Sydney", "weekdays": [1, 2, 3, 4, 5]},
    dry_run_note=("Records one ticker for real. The first fetch takes about three years of history; "
                  "repeating it only re-reads the last ten days."),
)

# --------------------------------------------------- squeeze & stop risk


class SqueezeWeeklyParams(BaseModel):
    symbols: list[str] | None = Field(None, description="Empty for the measurement universe in config/squeeze_universe.csv.")
    short_volume: bool = Field(True, description="Also refresh daily short volume (the slow part of a first run).")

    _norm = field_validator("symbols")(lambda cls, v: _tickers(v))


def _run_squeeze_weekly(params: SqueezeWeeklyParams, ctx: RunContext) -> Outcome:
    """Refresh short history, re-measure squeeze rates, re-validate stop risk.

    Measured 2026-10-12: a first-ever run pages ~7 years of short interest and
    short volume per name (~75 min for 109 names at 30 calls / 30 s); a weekly
    refresh fetches one page each. The stop-risk walk-forward took 10-20 min
    for the universe (bars + earnings dates per name, then ~2.5 s of
    simulation each). The dry run (one name) took 15 s.
    """
    from market_lab.probabilities.squeeze import SqueezeStore, load_universe, run_measurement
    from market_lab.probabilities.stop_risk import StopRiskStore, run_calibration

    dry = ctx.mode == "dry_run"
    symbols = (params.symbols or load_universe())[: (1 if dry else None)]
    if not symbols:
        return Outcome("insufficient_data", "no names -- build config/squeeze_universe.csv first")
    label = f"dry-run-{ctx.run_id[:8]}" if dry else None
    squeeze = run_measurement(symbols, volume=params.short_volume, run_date=label,
                              progress=ctx.progress, should_stop=ctx.should_stop)
    calib = run_calibration(symbols, run_date=label, progress=ctx.progress, should_stop=ctx.should_stop)
    if dry:
        SqueezeStore().delete_stats(label)
        StopRiskStore().delete_run(label)

    payload = {"squeeze_observations": squeeze.get("observations", 0), "squeeze_names": squeeze.get("names"),
               "stop_risk_predictions": calib.get("predictions", 0), "best_method": calib.get("best"),
               "failures": (squeeze.get("failures") or []) + (calib.get("failures") or [])}
    if not squeeze.get("observations") and not calib.get("predictions"):
        return Outcome("failed", "nothing measured -- " + "; ".join(payload["failures"][:2]), result=payload)
    what = "dry run measured" if dry else "measured"
    return Outcome("succeeded",
                   f"{what} {payload['squeeze_observations']} squeeze reports and {payload['stop_risk_predictions']}"
                   f" stop-risk predictions; best calibrated: {payload['best_method']}",
                   inputs={"symbols": len(symbols)}, result=payload)


SQUEEZE_WEEKLY = Kind(
    name="squeeze_weekly",
    label="Measure squeeze & stop-risk models",
    summary=("Refresh each name's short-interest history, re-measure what squeeze scores have preceded, and "
             "re-validate every stop-risk method walk-forward -- the rates the pages and briefs quote."),
    params_model=SqueezeWeeklyParams,
    run=_run_squeeze_weekly,
    describe=lambda p: (f"Measure squeeze & stop risk for {', '.join(p.symbols)}" if p.symbols
                        else "Measure squeeze & stop risk across the measurement universe"),
    default_schedule={"type": "weekly_at", "time": "11:00", "tz": "Australia/Sydney", "weekdays": [5]},
    dry_run_note="Measures one name under a throwaway label, then deletes it -- the stored rates are untouched.",
)


class SqueezeDailyParams(BaseModel):
    market_top: int = Field(50, ge=0, le=300, description="Market-wide squeeze-screen names to keep readings for.")
    stop_pct: float = Field(20, gt=0, le=200, description="The stop, in percent above the entry.")
    sessions: int = Field(5, ge=1, le=60)


def _run_squeeze_daily(params: SqueezeDailyParams, ctx: RunContext) -> Outcome:
    """Both squeeze screens, then stop-risk readings for the names that matter.

    ~3-7 s per reading (bars, earnings dates, two 20k-path simulations), so
    ~120 names is roughly 10 minutes. Measured 2026-10-12: both screens plus
    one reading (the dry run) took 50 s.
    """
    from moomoo import OpenQuoteContext

    from market_lab.data.router import market_of
    from market_lab.probabilities.squeeze import SqueezeStore, screen_market, screen_symbols
    from market_lab.probabilities.stop_risk import reading
    from market_lab.watchlist import load_watchlist

    dry = ctx.mode == "dry_run"
    store = SqueezeStore()
    watch = [t.ticker for t in load_watchlist()]
    from market_lab.data.gateway import quote_endpoint

    host, port = quote_endpoint()
    quote = OpenQuoteContext(host=host, port=port)
    try:
        ctx.progress("market squeeze screen")
        market = screen_market(quote, max(params.market_top, 1))
        store.save_screen("market", market)
        ctx.progress("watchlist squeeze screen")
        store.save_screen("watchlist", screen_symbols(quote, [t for t in watch if market_of(t) == "US"]))
        targets: list[str] = []
        for t in held_tickers() + watch + [r["symbol"] for r in market[: params.market_top]]:
            if t not in targets:
                targets.append(t)
        targets = targets[: (1 if dry else None)]
        done, failed = 0, []
        for i, t in enumerate(targets, 1):
            if ctx.should_stop():
                failed.append(f"{t}: stopped before it ran")
                continue
            ctx.progress(f"stop risk {t} ({i}/{len(targets)})")
            try:
                reading(t, stop=round(1 + params.stop_pct / 100, 4), sessions=params.sessions, refresh=True, ctx=quote)
                done += 1
            except Exception as exc:
                failed.append(f"{t}: {exc}")
    finally:
        quote.close()

    payload = {"market_screened": len(market), "readings": done, "failed": failed[:30], "targets": len(targets)}
    if not done:
        return Outcome("failed", f"no stop-risk readings -- {failed[0] if failed else 'nothing to read'}", result=payload)
    note = f"; {len(failed)} failed" if failed else ""
    return Outcome("succeeded", f"screened the market ({len(market)} kept) and refreshed {done} stop-risk readings{note}",
                   inputs={"targets": targets[:200]}, result=payload)


SQUEEZE_DAILY = Kind(
    name="squeeze_daily",
    label="Squeeze screen & stop-risk readings",
    summary=("Re-screen squeeze scores market-wide and on the watchlist, then refresh stop-risk readings for held, "
             "watched and top-screened names so the pages open instantly."),
    params_model=SqueezeDailyParams,
    run=_run_squeeze_daily,
    describe=lambda p: (f"Screen squeeze scores and refresh +{p.stop_pct:g}% / {p.sessions}-session stop risk for "
                        f"held, watched and the top {p.market_top} names"),
    # After the 09:00 chain archive and 09:15 volatility history.
    default_schedule={"type": "weekly_at", "time": "09:45", "tz": "Australia/Sydney", "weekdays": [1, 2, 3, 4, 5]},
    dry_run_note="Runs both screens for real (they only replace the cached screen) and one stop-risk reading.",
)

# ------------------------------------------------------------- level watch

_WATCH_KTYPES = ("5min", "15min", "30min", "1h", "4h", "daily")


class LevelWatchParams(BaseModel):
    symbol: str
    level: float = Field(gt=0)
    direction: Literal["above", "below"] = Field(
        description="Breached when price goes above / below the level.")
    rule: Literal["trade", "close"] = Field(
        "close",
        description=("'trade' breaches on any bar that trades through the level (a wave-entry "
                     "invalidation); 'close' needs a bar to close beyond it (a structural level, "
                     "where a wick back inside is a sweep, not a break)."))
    ktype: Literal["5min", "15min", "30min", "1h", "4h", "daily"] = "15min"
    note: str = Field("", max_length=300, description="Why this level matters, for the alert.")

    _sym = field_validator("symbol")(lambda cls, v: v.strip().upper())


@dataclass(frozen=True)
class LevelDecision:
    breached: bool | None        # None = could not decide
    bar_time: str | None
    price: float | None          # the price that decided it: low/high for trade, close for close
    reason: str


def _bar_minutes(ktype: str) -> int:
    from market_lab.core.ktypes import MINUTES_PER_BAR, resolve_ktype

    return MINUTES_PER_BAR.get(resolve_ktype(ktype), 1440)


def evaluate_level(bars: list[dict], *, level: float, direction: str, rule: str,
                   bar_minutes: int, as_of: dt.datetime) -> LevelDecision:
    """Pure: did the most recent eligible bar breach the level?

    **Which bar is eligible depends on the rule, and that is the point.** A
    trade through a level is real the moment it prints, so the forming bar
    counts. A *close* beyond a level is not real until the bar has closed --
    the forming bar's latest price is not its close -- so a bar still
    forming at `as_of` is skipped. This is the same distinction the brief's
    invalidation section had to learn: wave entries die on a trade, structural
    levels on a close.

    `bars` are dicts with time/open/high/low/close, oldest first; time is an
    aware ISO timestamp for the bar's *start*.
    """
    if not bars:
        return LevelDecision(None, None, None, "no bars returned")

    eligible = bars
    if rule == "close":
        span = dt.timedelta(minutes=bar_minutes)
        eligible = [b for b in bars if dt.datetime.fromisoformat(b["time"]) + span <= as_of]
        if not eligible:
            return LevelDecision(None, None, None, "no bar has closed yet")

    bar = eligible[-1]
    if rule == "trade":
        price = bar["low"] if direction == "below" else bar["high"]
    else:
        price = bar["close"]
    breached = price < level if direction == "below" else price > level
    verb = ("traded" if rule == "trade" else "closed") + (" below" if direction == "below" else " above")
    reason = (f"{verb} {level:g}: {'low' if rule == 'trade' and direction == 'below' else 'high' if rule == 'trade' else 'close'} "
              f"{price:g} on the bar starting {bar['time']}")
    if not breached:
        reason = f"not breached: {reason.split(': ', 1)[1]}"
    return LevelDecision(breached, bar["time"], float(price), reason)


def _run_level_watch(params: LevelWatchParams, ctx: RunContext) -> Outcome:
    from market_lab.data.router import get_ohlcv_with_timeout

    lookback = 10 if params.ktype == "daily" else 5
    df = get_ohlcv_with_timeout(params.symbol, ktype=params.ktype, lookback_days=lookback, timeout_seconds=30)
    if df is None or df.empty:
        return Outcome("insufficient_data", f"no {params.ktype} bars for {params.symbol}", breached=None)

    df.columns = [str(c).lower() for c in df.columns]
    index = df.index
    if index.tz is None:
        # US bars arrive as naive New York wall-clock time, ASX as aware.
        from market_lab.data.router import market_of

        tz = "Australia/Sydney" if market_of(params.symbol) == "AU" else "America/New_York"
        index = index.tz_localize(tz)
    tail = df.tail(6)
    bars = [
        {"time": ts.isoformat(), "open": float(r["open"]), "high": float(r["high"]),
         "low": float(r["low"]), "close": float(r["close"])}
        for ts, (_, r) in zip(index[-len(tail):], tail.iterrows())
    ]
    decision = evaluate_level(bars, level=params.level, direction=params.direction, rule=params.rule,
                              bar_minutes=_bar_minutes(params.ktype), as_of=ctx.scheduled_for)
    inputs = {"bars": bars, "level": params.level, "direction": params.direction,
              "rule": params.rule, "ktype": params.ktype, "as_of": ctx.scheduled_for.isoformat()}
    result = {"breached": decision.breached, "bar_time": decision.bar_time,
              "price": decision.price, "reason": decision.reason}
    if decision.breached is None:
        return Outcome("insufficient_data", decision.reason, inputs=inputs, result=result, breached=None)
    return Outcome("succeeded", decision.reason, inputs=inputs, result=result, breached=decision.breached)


def replay_level_watch(inputs: dict) -> LevelDecision:
    """Re-decide from stored inputs, without fetching anything."""
    return evaluate_level(
        inputs["bars"], level=inputs["level"], direction=inputs["direction"], rule=inputs["rule"],
        bar_minutes=_bar_minutes(inputs["ktype"]), as_of=dt.datetime.fromisoformat(inputs["as_of"]),
    )


LEVEL_WATCH = Kind(
    name="level_watch",
    label="Level watch",
    summary="Check whether a ticker traded or closed through a level, and open an alert when it does.",
    params_model=LevelWatchParams,
    run=_run_level_watch,
    describe=lambda p: (f"{p.symbol}: alert on a {p.ktype} {'trade' if p.rule == 'trade' else 'close'} "
                        f"{p.direction} {p.level:g}"),
    default_schedule={"type": "interval", "minutes": 30,
                      "window": {"tz": "America/New_York", "start": "09:30", "end": "16:30",
                                 "weekdays": [0, 1, 2, 3, 4]}},
    dry_run_note="Evaluates against live bars and shows the decision, but never opens or resolves an alert.",
    raises_alerts=True,
)

# --------------------------------------------------------------- registry

KINDS: dict[str, Kind] = {k.name: k for k in (REFRESH_MARKS, VOL_HISTORY, SQUEEZE_DAILY, SQUEEZE_WEEKLY,
                                              SWEEP, BRIEFS, SWING_PLANS, LEVEL_WATCH)}

# Imported after the task contract is defined; the runner stays in its own module.
from .forecast_tasks import forecast_kinds
KINDS.update({kind.name: kind for kind in forecast_kinds()})


def get_kind(name: str) -> Kind:
    try:
        return KINDS[name]
    except KeyError:
        raise ValueError(f"unknown task kind {name!r}; available: {', '.join(KINDS)}") from None


# ------------------------------------------------------------ alert logic


@dataclass(frozen=True)
class Transition:
    open: bool
    action: Literal["opened", "resolved"] | None
    healthy_count: int
    reason: str


RECOVERY_RUNS = 2


def transition(*, alert_open: bool, healthy_count: int, breached: bool | None) -> Transition:
    """What an alerting run does to the alert. Pure, so it is tested alone.

    The rules, from cs_alerts' `transition()`:
    - A run with no decision never resolves anything, and resets the recovery
      streak. "Could not tell" is not "fine".
    - A breach opens an alert, or keeps an open one open.
    - Resolving needs RECOVERY_RUNS clean runs in a row, so one bar that
      wanders back across the level does not close and reopen the alert.
    """
    if breached is None:
        return Transition(alert_open, None, 0, "no decision; alert state unchanged")
    if breached:
        return Transition(True, None if alert_open else "opened", 0,
                          "still breached" if alert_open else "breached")
    if not alert_open:
        return Transition(False, None, 0, "within the level")
    count = healthy_count + 1
    if count >= RECOVERY_RUNS:
        return Transition(False, "resolved", count, f"{count} clean runs in a row")
    return Transition(True, None, count, f"recovering ({count} of {RECOVERY_RUNS} clean runs)")

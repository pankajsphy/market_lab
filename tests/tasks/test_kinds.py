"""Each kind's run, with its data source faked, and the level decision."""

import datetime as dt
import sqlite3

import pandas as pd
import pytest

from market_lab.tasks import kinds
from market_lab.tasks.kinds import (
    BriefsParams, LevelWatchParams, RefreshMarksParams, RunContext, SweepParams, evaluate_level,
    replay_level_watch,
)

NY = dt.timezone(dt.timedelta(hours=-4))


def ctx(mode="scheduled", at=None):
    return RunContext(scheduled_for=at or dt.datetime(2026, 10, 7, 14, 0, tzinfo=NY), mode=mode,
                      run_id="abcdef0123456789")


def bars(*rows, start=dt.datetime(2026, 10, 7, 13, 0, tzinfo=NY), minutes=15):
    return [{"time": (start + dt.timedelta(minutes=minutes * i)).isoformat(),
             "open": o, "high": h, "low": l, "close": c} for i, (o, h, l, c) in enumerate(rows)]


# --------------------------------------------------------- level decision

# Four 15-min bars from 13:00; at 14:00 the 13:45 bar has just closed.
# The last bar wicks to 98 but closes at 101.
WICK = bars((102, 103, 101, 102), (102, 102, 100.5, 101), (101, 102, 100.2, 101.5), (101, 101.5, 98, 101))


def test_trade_rule_breaches_on_a_wick():
    d = evaluate_level(WICK, level=100, direction="below", rule="trade", bar_minutes=15,
                       as_of=dt.datetime(2026, 10, 7, 14, 0, tzinfo=NY))
    assert d.breached is True and d.price == 98


def test_close_rule_ignores_the_wick():
    d = evaluate_level(WICK, level=100, direction="below", rule="close", bar_minutes=15,
                       as_of=dt.datetime(2026, 10, 7, 14, 0, tzinfo=NY))
    assert d.breached is False and d.price == 101


def test_close_rule_skips_the_forming_bar():
    forming = WICK[:-1] + bars((101, 101, 97, 97), start=dt.datetime(2026, 10, 7, 13, 45, tzinfo=NY))
    d = evaluate_level(forming, level=100, direction="below", rule="close", bar_minutes=15,
                       as_of=dt.datetime(2026, 10, 7, 13, 50, tzinfo=NY))
    assert d.breached is False and d.bar_time == WICK[2]["time"]   # the last *closed* bar
    d = evaluate_level(forming, level=100, direction="below", rule="trade", bar_minutes=15,
                       as_of=dt.datetime(2026, 10, 7, 13, 50, tzinfo=NY))
    assert d.breached is True                                          # a trade counts at once


def test_above_direction_uses_high_and_close():
    up = bars((100, 106, 99, 104))
    as_of = dt.datetime(2026, 10, 7, 14, 0, tzinfo=NY)
    assert evaluate_level(up, level=105, direction="above", rule="trade", bar_minutes=15, as_of=as_of).breached
    assert not evaluate_level(up, level=105, direction="above", rule="close", bar_minutes=15, as_of=as_of).breached


def test_no_bars_is_no_decision():
    d = evaluate_level([], level=1, direction="below", rule="trade", bar_minutes=15,
                       as_of=dt.datetime(2026, 10, 7, tzinfo=NY))
    assert d.breached is None


def test_level_watch_run_stores_inputs_that_replay(monkeypatch):
    index = pd.DatetimeIndex([pd.Timestamp(b["time"]).tz_convert("America/New_York").tz_localize(None)
                              for b in WICK])
    frame = pd.DataFrame([{k: b[k] for k in ("open", "high", "low", "close")} for b in WICK], index=index)
    import market_lab.data.router as router

    monkeypatch.setattr(router, "get_ohlcv_with_timeout", lambda *a, **k: frame)
    params = LevelWatchParams(symbol="aapl", level=100, direction="below", rule="trade")
    out = kinds.LEVEL_WATCH.run(params, ctx())
    assert out.status == "succeeded" and out.breached is True
    assert replay_level_watch(out.inputs).breached is True


def test_level_watch_without_bars_is_insufficient(monkeypatch):
    import market_lab.data.router as router

    monkeypatch.setattr(router, "get_ohlcv_with_timeout", lambda *a, **k: pd.DataFrame())
    out = kinds.LEVEL_WATCH.run(LevelWatchParams(symbol="X", level=1, direction="above"), ctx())
    assert out.status == "insufficient_data" and out.breached is None


# ---------------------------------------------------------------- refresh


def test_refresh_marks_reports_rows(monkeypatch, tmp_path):
    import market_lab.options.archive as archive
    import market_lab.options.marks_db as marks_db

    monkeypatch.setattr(marks_db, "OptionMarksDB", lambda *a, **k: object())
    monkeypatch.setattr(marks_db, "export_parquet", lambda db: [tmp_path / "2026.parquet"])
    monkeypatch.setattr(archive, "refresh", lambda s, e, db, on_symbol: archive.RefreshResult(
        as_of="2026-10-06", rows=120, by_symbol={"AAPL": 120}))
    out = kinds.REFRESH_MARKS.run(RefreshMarksParams(), ctx())
    assert out.status == "succeeded" and "120 contracts" in out.summary
    assert out.result["exported"] == ["2026.parquet"]


def test_refresh_marks_with_no_rows_fails(monkeypatch):
    import market_lab.options.archive as archive
    import market_lab.options.marks_db as marks_db

    monkeypatch.setattr(marks_db, "OptionMarksDB", lambda *a, **k: object())
    monkeypatch.setattr(marks_db, "export_parquet", lambda db: [])
    monkeypatch.setattr(archive, "refresh", lambda s, e, db, on_symbol: archive.RefreshResult(
        as_of="2026-10-06", rows=0, notes=["OpenD not reachable"]))
    out = kinds.REFRESH_MARKS.run(RefreshMarksParams(), ctx())
    assert out.status == "failed" and "OpenD not reachable" in out.summary


# ------------------------------------------------------------------ sweep


def test_sweep_dry_run_measures_one_ticker_and_deletes_its_rows(monkeypatch, tmp_path):
    import market_lab.probabilities.db as pdb
    import market_lab.probabilities.sweep as sweep

    db = pdb.ProbabilityDB(tmp_path / "p.db")
    monkeypatch.setattr(pdb, "ProbabilityDB", lambda *a, **k: db)
    seen = {}

    def fake_sweep(**kw):
        seen.update(kw)
        with sqlite3.connect(db.db_path) as conn:
            # What the real sweep would leave behind under the throwaway label,
            # next to a genuine run that must survive the clean-up.
            for label in (kw["run_date"], "2026-10-02"):
                conn.execute("INSERT INTO setup_stats(run_date, ticker, setup, horizon, ktype, created_at)"
                             " VALUES (?, 'AAPL', 'ab_cd', 'swing', 'daily', '2026-10-07')", (label,))
        return sweep.SweepResult(run_date=kw["run_date"], measured=4, tickers=1, failures=[], refused=None)

    monkeypatch.setattr(sweep, "run_sweep", fake_sweep)
    out = kinds.SWEEP.run(SweepParams(), ctx(mode="dry_run"))
    assert out.status == "succeeded"
    assert seen["limit"] == 1 and seen["run_date"] == "dry-run-abcdef01"
    with sqlite3.connect(db.db_path) as conn:
        labels = [r[0] for r in conn.execute("SELECT run_date FROM setup_stats")]
    assert labels == ["2026-10-02"]


def test_sweep_refusal_is_a_failure(monkeypatch, tmp_path):
    import market_lab.probabilities.db as pdb
    import market_lab.probabilities.sweep as sweep

    db = pdb.ProbabilityDB(tmp_path / "p.db")
    monkeypatch.setattr(pdb, "ProbabilityDB", lambda *a, **k: db)
    monkeypatch.setattr(sweep, "run_sweep", lambda **kw: sweep.SweepResult(
        run_date="2026-10-07", measured=0, tickers=0, failures=[], refused="quota would be exceeded"))
    out = kinds.SWEEP.run(SweepParams(), ctx())
    assert out.status == "failed" and "quota" in out.summary


# ----------------------------------------------------------------- briefs


def test_briefs_dry_run_writes_one(monkeypatch):
    import market_lab.dashboard_api.claude_routes as cr

    written = []

    def fake_write(symbol):
        written.append(symbol)
        return cr.BriefResult(symbol=symbol, text=f"# {symbol} brief\nbody", saved=True, error=None, duration_ms=5)

    monkeypatch.setattr(cr, "write_brief", fake_write)
    out = kinds.BRIEFS.run(BriefsParams(source="tickers", tickers=["aapl", "nvda"]), ctx(mode="dry_run"))
    assert written == ["AAPL"] and out.status == "succeeded"
    assert out.result["written"][0]["title"] == "AAPL brief"


def test_briefs_all_failed_is_failed(monkeypatch):
    import market_lab.dashboard_api.claude_routes as cr

    monkeypatch.setattr(cr, "write_brief", lambda s: cr.BriefResult(
        symbol=s, text="", saved=False, error="bridge timed out", duration_ms=0))
    out = kinds.BRIEFS.run(BriefsParams(source="tickers", tickers=["AAPL"]), ctx())
    assert out.status == "failed" and "timed out" in out.summary


def test_briefs_with_no_targets_is_insufficient():
    out = kinds.BRIEFS.run(BriefsParams(source="tickers", tickers=[]), ctx())
    assert out.status == "insufficient_data"


# ------------------------------------------------------------ swing plans


def test_swing_plans_dry_run_writes_one(monkeypatch):
    import market_lab.dashboard_api.swing_routes as sr

    written = []

    def fake_write(symbol):
        written.append(symbol)
        return sr.PlanResult(symbol, True, plan_id=7, title=f"{symbol} | basing", duration_ms=5)

    monkeypatch.setattr(sr, "write_plan", fake_write)
    out = kinds.SWING_PLANS.run(kinds.SwingPlansParams(source="tickers", tickers=["pls.ax", "ltr.ax"]),
                                ctx(mode="dry_run"))
    assert written == ["PLS.AX"] and out.status == "succeeded"
    assert out.result["written"][0] == {"symbol": "PLS.AX", "plan_id": 7, "title": "PLS.AX | basing", "duration_ms": 5}


def test_swing_plans_respect_the_limit_and_report_failures(monkeypatch):
    import market_lab.dashboard_api.swing_routes as sr

    monkeypatch.setattr(sr, "write_plan", lambda s: sr.PlanResult(s, s != "B", plan_id=1, title=s,
                                                                   error=None if s != "B" else "no price history"))
    out = kinds.SWING_PLANS.run(kinds.SwingPlansParams(source="tickers", tickers=["A", "B", "C"], limit=2), ctx())
    assert out.result["targets"] == ["A", "B"]
    assert out.status == "succeeded" and "1 failed" in out.summary


def test_swing_plans_all_failed_is_failed(monkeypatch):
    import market_lab.dashboard_api.swing_routes as sr

    monkeypatch.setattr(sr, "write_plan", lambda s: sr.PlanResult(s, False, error="bridge timed out"))
    out = kinds.SWING_PLANS.run(kinds.SwingPlansParams(source="tickers", tickers=["AAPL"]), ctx())
    assert out.status == "failed" and "timed out" in out.summary


def test_catalogue_exposes_schemas():
    from market_lab.tasks.service import kinds_catalogue

    cat = {k["name"]: k for k in kinds_catalogue()}
    assert set(cat) == {"refresh_option_marks", "option_vol_history", "squeeze_daily", "squeeze_weekly", "probability_sweep",
                         "watchlist_briefs", "swing_plans", "level_watch", "refresh_price_forecasts", "evaluate_price_forecasts"}
    assert "rule" in cat["level_watch"]["params_schema"]["properties"]
    assert cat["level_watch"]["raises_alerts"] and not cat["probability_sweep"]["raises_alerts"]


# ------------------------------------------------------- squeeze & stop risk


def test_squeeze_weekly_dry_run_measures_one_name_and_leaves_no_rows(monkeypatch, tmp_path):
    import market_lab.probabilities.squeeze as sq
    import market_lab.probabilities.stop_risk as sr

    sq_store, sr_store = sq.SqueezeStore(tmp_path / "p.db"), sr.StopRiskStore(tmp_path / "p.db")
    monkeypatch.setattr(sq, "SqueezeStore", lambda *a, **k: sq_store)
    monkeypatch.setattr(sr, "StopRiskStore", lambda *a, **k: sr_store)
    monkeypatch.setattr(sq, "load_universe", lambda *a, **k: ["AAA", "BBB"])
    seen = {}

    def fake_measure(symbols, *, run_date=None, **kw):
        seen["measure"] = (symbols, run_date)
        sq_store.save_stats(run_date, [])
        return {"observations": 10, "names": 1, "failures": []}

    def fake_calibrate(symbols, *, run_date=None, **kw):
        seen["calibrate"] = (symbols, run_date)
        sr_store.save_pool_counts(run_date, {"all": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]})
        return {"predictions": 5, "best": "hist_regime", "failures": []}

    monkeypatch.setattr(sq, "run_measurement", fake_measure)
    monkeypatch.setattr(sr, "run_calibration", fake_calibrate)
    from market_lab.tasks.kinds import SqueezeWeeklyParams

    out = kinds.SQUEEZE_WEEKLY.run(SqueezeWeeklyParams(), ctx(mode="dry_run"))
    assert out.status == "succeeded" and "hist_regime" in out.summary
    assert seen["measure"][0] == ["AAA"] and seen["measure"][1].startswith("dry-run-")
    assert sr_store.latest_pool_counts() == {}                      # the throwaway run was deleted


def test_squeeze_daily_screens_then_reads(monkeypatch, tmp_path):
    import moomoo

    import market_lab.probabilities.squeeze as sq
    import market_lab.probabilities.stop_risk as sr
    import market_lab.watchlist as wl

    class Q:
        def __init__(self, *a, **k): ...
        def close(self): ...

    store = sq.SqueezeStore(tmp_path / "p.db")
    monkeypatch.setattr(moomoo, "OpenQuoteContext", Q)
    monkeypatch.setattr(sq, "SqueezeStore", lambda *a, **k: store)
    monkeypatch.setattr(sq, "screen_market", lambda q, k: [{"symbol": "WOLF", "score": 100.0, "short_percent": 50.0,
                                                            "days_to_cover": 11.0}])
    monkeypatch.setattr(sq, "screen_symbols", lambda q, syms: [])
    monkeypatch.setattr(wl, "load_watchlist", lambda: [])
    monkeypatch.setattr(kinds, "held_tickers", lambda: ["ZIP.AX"])
    read = []
    monkeypatch.setattr(sr, "reading", lambda t, **kw: read.append((t, kw["stop"], kw["sessions"])))
    from market_lab.tasks.kinds import SqueezeDailyParams

    out = kinds.SQUEEZE_DAILY.run(SqueezeDailyParams(market_top=5), ctx())
    assert out.status == "succeeded" and read == [("ZIP.AX", 1.2, 5), ("WOLF", 1.2, 5)]
    assert list(store.latest_screen("market")["symbol"]) == ["WOLF"]

"""Stored IV history: the fetch, the store, the measures and their wording."""

import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from market_lab.data.moomoo_options import underlying_history
from market_lab.options import vol_history as vh
from market_lab.options.vol_history import FORWARD, VolHistoryStore, summarize


def sessions(n, start="2025-01-01"):
    return [d.date().isoformat() for d in pd.bdate_range(start, periods=n)]


def frame(iv, hv, **extra):
    n = len(iv)
    data = {"session": sessions(n), "iv": iv, "hv30": hv, "underlying_price": [100.0] * n,
            "call_volume": [1000.0] * n, "put_volume": [500.0] * n,
            "call_oi": [10_000.0] * n, "put_oi": [8_000.0] * n}
    data.update(extra)
    return pd.DataFrame(data)


# ---------------------------------------------------------------- measures


def test_rank_and_percentile_follow_moomoos_definitions():
    iv = list(np.linspace(20, 40, 300)) + [30.0]
    s = summarize(frame(iv, [25.0] * len(iv)))
    year = pd.Series(iv[-252:])
    assert s["iv_percentile"] == round(float((year < 30).mean() * 100), 1)    # share strictly lower
    assert s["iv_rank"] == round((30 - year.min()) / (year.max() - year.min()) * 100, 1)
    assert s["ranked_over"] == 252


def test_volatility_risk_premium_compares_iv_with_the_realised_that_followed():
    # IV is always 30; realised runs at 20 for the first half, 40 after.
    n = 400
    hv = [20.0] * 200 + [40.0] * 200
    s = summarize(frame([30.0] * n, hv))
    premium = pd.Series([30.0] * n) - pd.Series(hv).shift(-FORWARD)
    recent = premium.dropna().tail(252)
    assert s["vrp"]["median_year"] == round(recent.median(), 3)
    assert s["vrp"]["share_overpriced_year"] == round(float((recent > 0).mean() * 100), 1)
    assert s["vrp"]["samples_all"] == n - FORWARD
    latest = s["vrp"]["latest"]
    assert latest["realised"] == 40.0 and latest["premium"] == -10.0


def test_short_history_gives_no_percentiles():
    s = summarize(frame([30.0] * 30, [20.0] * 30))
    assert s["iv_percentile"] is None and s["vrp"]["median_year"] is None
    assert s["iv"] == 30.0 and s["iv_minus_hv30"] == 10.0


def test_put_call_oi_uses_the_newest_session_that_has_it():
    n = 100
    call_oi = [10_000.0] * (n - 1) + [float("nan")]          # the newest is unpublished
    s = summarize(frame([30.0] * n, [20.0] * n, call_oi=call_oi))
    assert s["put_call_oi"] == 0.8
    assert s["put_call_oi_session"] == sessions(n)[-2]


def test_empty_history():
    assert summarize(pd.DataFrame(columns=vh.COLUMNS)) == {"sessions": 0}


# ------------------------------------------------------------------- fetch


class FakeHistoryCtx:
    """Pages the way the SDK does: (ret, frame, next_key)."""

    def __init__(self, vol_pages, stat_pages):
        self.vol_pages, self.stat_pages = vol_pages, stat_pages
        self.calls = []

    def _page(self, pages, key):
        i = 0 if key is None else int(key)
        nxt = str(i + 1) if i + 1 < len(pages) else None
        return 0, pages[i], nxt

    def get_option_underlying_his_volatility(self, code, begin_time, end_time, page_req_key=None):
        self.calls.append(("vol", begin_time, end_time, page_req_key))
        return self._page(self.vol_pages, page_req_key)

    def get_option_underlying_his_statistic(self, code, begin_time, end_time, page_req_key=None):
        self.calls.append(("stat", begin_time, end_time, page_req_key))
        return self._page(self.stat_pages, page_req_key)


def vol_page(days, iv=30.0):
    return pd.DataFrame({"code": "US.X", "name": "X", "time": days, "timestamp": 0.0,
                         "iv": [iv] * len(days), "hv": ["N/A"] + [20.0] * (len(days) - 1),
                         "underlying_price": [10.0] * len(days)})


def stat_page(days, call_oi):
    n = len(days)
    return pd.DataFrame({"code": "US.X", "name": "X", "time": days, "timestamp": 0.0,
                         "option_volume": 0, "call_volume": [0] + [100] * (n - 1),
                         "put_volume": [0] + [50] * (n - 1), "put_call_volume_ratio": "N/A",
                         "option_open_interest": 0, "call_open_interest": call_oi,
                         "put_open_interest": [0 if c == 0 else 40 for c in call_oi],
                         "put_call_open_interest_ratio": "N/A", "underlying_price": 10.0})


def test_history_pages_joins_and_marks_placeholders_missing():
    d = sessions(6)
    ctx = FakeHistoryCtx([vol_page(d[3:]), vol_page(d[:3])],          # newest page first, like the feed
                         [stat_page(d[3:], [80, 80, 0]), stat_page(d[:3], [80, 80, 80])])
    out = underlying_history(ctx, "US.X", "2025-01-01", "2025-01-08")
    assert list(out["session"]) == d                                  # oldest first, no duplicates
    assert sum(1 for c in ctx.calls if c[0] == "vol") == 2
    assert math.isnan(out["hv30"].iloc[3])                             # "N/A" is missing, not text
    assert math.isnan(out["call_volume"].iloc[0])                      # 0/0 volume is the placeholder
    assert math.isnan(out["call_oi"].iloc[-1]) and math.isnan(out["put_oi"].iloc[-1])   # unpublished OI
    assert out["call_oi"].iloc[-2] == 80


def test_update_fetches_everything_once_then_only_the_overlap(tmp_path, monkeypatch):
    store = VolHistoryStore(tmp_path / "m.db")
    d = sessions(5, "2026-09-28")
    ctx = FakeHistoryCtx([vol_page(d)], [stat_page(d, [80] * 5)])
    first = vh.update(ctx, store, "NVDA", through=dt.date(2026, 10, 2))
    assert first.began == vh.EARLIEST and first.fetched == 5
    again = vh.update(ctx, store, "NVDA", through=dt.date(2026, 10, 2))
    assert again.began == (dt.date.fromisoformat(d[-1]) - dt.timedelta(days=vh.OVERLAP_DAYS)).isoformat()
    assert len(store.read("NVDA")) == 5                                 # replaced, not doubled
    assert vh.is_current(store, "NVDA", dt.date(2026, 10, 2))


def test_load_serves_stored_rows_when_refresh_fails(tmp_path):
    store = VolHistoryStore(tmp_path / "m.db")
    store.write("NVDA", frame([30.0] * 3, [20.0] * 3))

    class Broken:
        def get_option_underlying_his_volatility(self, *a, **k):
            raise RuntimeError("gateway down")

    out, note = vh.load("NVDA", store=store, ctx=Broken(), through=dt.date(2030, 1, 1))
    assert len(out) == 3 and "gateway down" in note


# ----------------------------------------------------------------- wording


def test_brief_lines_name_the_habit_not_just_the_level():
    from market_lab.dashboard_api.claude_routes import describe_vol_history

    iv = list(np.linspace(40, 60, 260)) + [31.0]
    lines = describe_vol_history(summarize(frame(iv, [25.0] * len(iv))))
    text = "\n".join(lines)
    assert "lowest of the past year" in text
    assert "premium: IV exceeded the realised move" in text
    assert "percentile of its year" in text
    assert "1th" not in text and "2th" not in text and "3th" not in text
    assert describe_vol_history({"sessions": 0}) == []


# -------------------------------------------------------------------- task


def test_vol_history_kind_records_each_target(monkeypatch, tmp_path):
    import moomoo

    from market_lab.tasks import kinds
    from market_lab.tasks.kinds import RunContext, VolHistoryParams

    class Ctx:
        def __init__(self, *a, **k): ...
        def close(self): ...

    monkeypatch.setattr(moomoo, "OpenQuoteContext", Ctx)
    monkeypatch.setattr(vh, "VolHistoryStore", lambda *a, **k: VolHistoryStore(tmp_path / "m.db"))
    seen = []

    def fake_update(ctx, store, symbol, **kw):
        seen.append(symbol)
        if symbol == "BAD":
            raise RuntimeError("unknown stock")
        store.write(symbol, frame([30.0], [20.0]))
        return vh.UpdateResult(symbol, 1, "2025-01-01", "2025-01-01", vh.EARLIEST)

    monkeypatch.setattr(vh, "update", fake_update)
    monkeypatch.setattr("time.sleep", lambda s: None)
    ctx = RunContext(scheduled_for=dt.datetime(2026, 10, 7, tzinfo=dt.timezone.utc), mode="scheduled", run_id="r" * 16)
    out = kinds.VOL_HISTORY.run(VolHistoryParams(symbols=["nvda", "BAD"]), ctx)
    assert seen == ["NVDA", "BAD"]
    assert out.status == "succeeded" and "1 ticker" in out.summary and "1 failed" in out.summary

    dry = RunContext(scheduled_for=ctx.scheduled_for, mode="dry_run", run_id="r" * 16)
    seen.clear()
    kinds.VOL_HISTORY.run(VolHistoryParams(symbols=["AAPL", "TSLA"]), dry)
    assert seen == ["AAPL"]

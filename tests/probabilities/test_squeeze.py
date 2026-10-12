"""The squeeze measurement: no lookahead, the right fields, honest bands."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from market_lab.probabilities import squeeze as sq
from market_lab.probabilities.squeeze import (
    RUNUP_SESSIONS, SqueezeStore, knowable_at, label, measure, observations, reading, squeeze_score,
)


# ------------------------------------------------------------------- score


def test_score_matches_the_circulated_formula_with_real_fields():
    assert squeeze_score(8.458, 3.98) == 57.72           # GME, 2026-09-30
    assert squeeze_score(1.974, 2.09) == 23.34           # NFLX
    assert squeeze_score(25, 9) == 100.0
    assert squeeze_score(0, 0) == 0.0
    # Continuous at the joins.
    assert squeeze_score(14.999, 0) == pytest.approx(squeeze_score(15, 0), abs=0.01)
    assert squeeze_score(0, 4.999) == pytest.approx(squeeze_score(0, 5), abs=0.01)


def test_score_reads_the_feeds_column_names():
    """The circulated script read shortPercent/daysToCover and scored GME 0."""
    row = pd.Series({"short_percent": 8.458, "days_to_cover": 3.98, "timestamp_str": "2026-09-30"})
    assert squeeze_score(row["short_percent"], row["days_to_cover"]) > 50
    assert row.get("shortPercent") is None                # the bug: these names do not exist


def test_missing_inputs_score_none_not_zero():
    assert squeeze_score(None, 3) is None and squeeze_score(float("nan"), 3) is None


# ---------------------------------------------------------- no lookahead


def test_knowable_after_publication_lag_skipping_holidays():
    assert knowable_at(dt.date(2026, 9, 15)) == dt.date(2026, 9, 25)
    # Columbus Day (federal) pushes it later -- late is the safe direction.
    assert knowable_at(dt.date(2026, 9, 30)) == dt.date(2026, 10, 13)


def bars(n=120, start="2026-01-02", price=10.0, jump_at=None, jump=0.0):
    idx = pd.bdate_range(start, periods=n)
    close = np.full(n, price)
    high = close * 1.01
    if jump_at is not None:
        high[jump_at] = price * (1 + jump)
    return pd.DataFrame({"high": high, "low": close * 0.99, "close": close}, index=idx)


def test_entry_is_the_session_after_publication():
    b = bars()
    si = pd.DataFrame({"settlement": ["2026-01-15"], "short_percent": [12.0], "days_to_cover": [4.0]})
    o = observations("X", si, b)
    known = pd.Timestamp(knowable_at(dt.date(2026, 1, 15)))
    assert pd.Timestamp(o["entry_date"].iloc[0]) > known


@pytest.mark.parametrize("jump,hit", [(0.20, True), (0.199, False)])
def test_runup_threshold_is_inclusive(jump, hit):
    b = bars()
    si = pd.DataFrame({"settlement": ["2026-01-15"], "short_percent": [12.0], "days_to_cover": [4.0]})
    entry = observations("X", si, b)["entry_date"].iloc[0]
    i = b.index.get_loc(pd.Timestamp(entry))
    o = observations("X", si, bars(jump_at=i + 5, jump=jump))
    assert bool(o["squeeze"].iloc[0]) is hit


def test_a_jump_before_entry_or_after_the_window_does_not_count():
    b = bars()
    si = pd.DataFrame({"settlement": ["2026-01-15"], "short_percent": [12.0], "days_to_cover": [4.0]})
    i = b.index.get_loc(pd.Timestamp(observations("X", si, b)["entry_date"].iloc[0]))
    assert not observations("X", si, bars(jump_at=i, jump=0.5))["squeeze"].iloc[0]                    # entry day itself
    assert not observations("X", si, bars(jump_at=i + RUNUP_SESSIONS + 1, jump=0.5))["squeeze"].iloc[0]


def test_unfinished_windows_are_left_out():
    b = bars(n=30)            # entry is session 18, so 20 more do not exist
    si = pd.DataFrame({"settlement": ["2026-01-15"], "short_percent": [12.0], "days_to_cover": [4.0]})
    assert observations("X", si, b).empty


def test_short_volume_uses_only_sessions_before_entry():
    b = bars()
    si = pd.DataFrame({"settlement": ["2026-03-31"], "short_percent": [12.0], "days_to_cover": [4.0]})
    entry = pd.Timestamp(observations("X", si, b)["entry_date"].iloc[0])
    sessions = b.index
    sv = pd.DataFrame({"session": [d.date().isoformat() for d in sessions],
                       "short_percent": [10.0 if d < entry else 99.0 for d in sessions]})
    o = observations("X", si, b, sv)
    assert o["sv_ratio"].iloc[0] == pytest.approx(1.0)          # the 99s on/after entry are unseen


# ----------------------------------------------------------------- bands


def synthetic(n_high=60, n_low=60, rate_high=0.5, rate_low=0.1):
    rows = []
    for i in range(n_high):
        rows.append({"symbol": f"H{i % 6}", "entry_date": "2024-01-01", "short_percent": 25.0, "days_to_cover": 6.0,
                     "score": 100.0, "si_change": 1.0, "above_sma": True, "sv_ratio": 1.2, "realised_vol": 0.9,
                     "squeeze": i < n_high * rate_high, "fwd_return": 0.0, "max_runup": 0.1})
    for i in range(n_low):
        rows.append({"symbol": f"L{i % 6}", "entry_date": "2022-01-01", "short_percent": 2.0, "days_to_cover": 1.0,
                     "score": 14.0, "si_change": 0.0, "above_sma": False, "sv_ratio": 0.8, "realised_vol": 0.3,
                     "squeeze": i < n_low * rate_low, "fwd_return": 0.0, "max_runup": 0.1})
    return pd.DataFrame(rows)


def test_measure_reports_base_rate_and_bounds():
    stats = {(s.dimension, s.band): s for s in measure(synthetic())}
    base = stats[("all", "every report")]
    assert base.n == 120 and base.rate == pytest.approx(0.3)
    hi = stats[("score_band", "75-100")]
    assert hi.rate == 0.5 and hi.base_rate == pytest.approx(0.3) and hi.beats_base
    assert not stats[("score_band", "0-25")].beats_base
    assert stats[("score_within_vol", "vol>=80% | score 75-100")].n == 60
    assert stats[("all_catalysts", "score>=50 + above SMA20 + short volume >=1.1x")].n == 60
    assert stats[("conditions_met", "4 of 4")].n == 60


def test_measure_since_excludes_earlier_reports():
    recent = {(s.dimension, s.band): s for s in measure(synthetic(), period="2023+", since="2023-01-01")}
    assert recent[("all", "every report")].n == 60


def test_thin_bands_are_flagged():
    stats = measure(synthetic(n_high=5, n_low=60))
    assert next(s for s in stats if s.band == "75-100").thin


# ---------------------------------------------------------- store/reading


def test_store_roundtrip_and_reading(tmp_path):
    store = SqueezeStore(tmp_path / "p.db")
    store.save_stats("2026-10-12", measure(synthetic()))
    r = reading(25.0, 6.0, above_sma=True, sv_ratio=1.2, realised_vol=0.9, stats=store.latest_stats())
    assert r["score"] == 100.0 and r["conditions_met"] == 4
    m = r["measured"]
    assert m["base"]["rate"] == pytest.approx(0.3)
    assert m["score_band"]["band"] == "75-100" and m["score_within_vol"]["band"] == "vol>=80% | score 75-100"


def test_reading_without_stats_says_not_measured():
    r = reading(12.0, 4.0, above_sma=False, sv_ratio=None)
    assert r["measured"] is None and r["conditions_met"] == 2


def test_brief_wording_quotes_only_measured_rates(tmp_path):
    from market_lab.dashboard_api.claude_routes import describe_squeeze

    store = SqueezeStore(tmp_path / "p.db")
    store.save_stats("2026-10-12", measure(synthetic()))
    r = reading(25.0, 6.0, above_sma=True, sv_ratio=1.2, realised_vol=0.9, stats=store.latest_stats())
    text = "\n".join(describe_squeeze(r))
    assert "a score, not a probability" in text
    assert "50% (n=60" in text and "followed 30% of all reports" in text
    # Every high-vol name here is also high-score, so within volatility the
    # score adds nothing -- and the verdict must say so, not repeat the 50%.
    assert "does not beat the same-volatility base rate of 50%" in text

    unmeasured = "\n".join(describe_squeeze(reading(12.0, 4.0, above_sma=False, sv_ratio=None)))
    assert "not measured yet" in unmeasured and "%" not in unmeasured.split("not measured")[1]


# ------------------------------------------------------------------ screen


class FakeRankCtx:
    """A short-selling rank sorted by ratio, 35 per page, plus basicinfo."""

    def __init__(self, rows):
        self.rows = rows
        self.pages = 0

    def get_short_selling_rank(self, market, sort_field, sort_dir, count, offset):
        self.pages += 1
        page = pd.DataFrame(self.rows[offset: offset + count])
        return 0, (len(self.rows), page)

    def get_stock_basicinfo(self, market, stock_type, code_list):
        return 0, pd.DataFrame({"code": code_list,
                                "stock_type": ["ETF" if c.endswith("ETF") else "STOCK" for c in code_list]})

    def get_short_interest(self, code, next_key=None, num=None):
        frame = pd.DataFrame({"timestamp": [1.0], "timestamp_str": ["2026-09-30"], "shares_short": [1.0],
                              "short_percent": [1.0], "avg_daily_share_volume": [1.0], "days_to_cover": [1.0],
                              "close_price": [1.0], "last_close_price": [1.0]})
        return 0, frame, pd.DataFrame()


def rank_row(sym, ratio, dtc, price=10.0, name=None):
    return {"security": f"US.{sym}", "name": name or sym, "close_price": price, "short_position_ratio": ratio,
            "days_to_cover": dtc, "change_ratio_5d": 1.0}


def test_screen_orders_ties_by_short_interest_and_filters_non_common(monkeypatch):
    monkeypatch.setattr("market_lab.data.moomoo_limits.RateLimiter.acquire", lambda self: None)
    rows = [rank_row("PFD", 900, 9, name="ACME DEP SHS PFD"), rank_row("XETF", 60, 9),
            rank_row("PENNY", 50, 9, price=0.5), rank_row("A", 40, 6), rank_row("B", 30, 9),
            rank_row("C", 25, 2)] + [rank_row(f"Z{i}", 4.0, 1.0) for i in range(100)]
    ctx = FakeRankCtx(rows)
    got = sq.screen_market(ctx, 3)
    assert [r["symbol"] for r in got] == ["A", "B", "C"]          # A and B tie at 100; A has more SI
    assert got[0]["capped_total"] == 2 and got[0]["report_date"] == "2026-09-30"
    assert ctx.pages == 1                                           # nothing below 20% could catch up


def test_screen_keeps_paging_while_a_later_name_could_still_qualify(monkeypatch):
    monkeypatch.setattr("market_lab.data.moomoo_limits.RateLimiter.acquire", lambda self: None)
    rows = [rank_row(f"H{i}", 25.0, 1.0) for i in range(35)] + [rank_row("LATE", 21.0, 9.0)] + \
           [rank_row(f"Z{i}", 4.0, 1.0) for i in range(40)]
    got = sq.screen_market(FakeRankCtx(rows), 1)
    assert got[0]["symbol"] == "LATE"                               # 100, found on page two


def test_reports_published_before_the_bars_begin_are_dropped():
    """WOLF relisted in 2025: its 2019-2025 reports must not all enter on the first bar."""
    b = bars(start="2026-01-02")
    si = pd.DataFrame({"settlement": ["2021-06-15", "2021-06-30", "2026-01-15"],
                       "short_percent": [12.0, 12.0, 12.0], "days_to_cover": [4.0, 4.0, 4.0]})
    o = observations("X", si, b)
    assert list(o["settlement"]) == ["2026-01-15"]

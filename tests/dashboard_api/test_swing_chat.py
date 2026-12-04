"""The chat under a swing plan: the exchange clock, today's session from
intraday bars, the plan's ladder against the latest price, and the prompt
(plan on the first turn, a fresh NOW block on every turn)."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from market_lab.dashboard_api import claude_bridge, swing_chat, swing_routes
from market_lab.dashboard_api.claude_routes import AskRequest, _prompt
from market_lab.dashboard_api.swing_plans_db import SwingPlansDB

# Fri 4 Dec 2026, 14:07 Sydney (AEDT, UTC+11).
FRI_1407_SYD = datetime(2026, 12, 4, 3, 7, tzinfo=timezone.utc)

PROFILE = {
    "session": "2026-12-03", "price": 2.50, "prev_close": 2.45, "decimals": 2, "atr": 0.10,
    "change_pct": 2.0, "day_low": 2.40, "day_high": 2.52, "streak": 9, "atr_pct": 4.0, "gap_share": 0.18,
    "beta": 1.4, "mas": {}, "rsi": 70.0, "macd": {"histogram": 0.01, "sign": "positive", "sessions_since_flip": 4},
    "volume": {"last": 1e6, "avg20": 8e5, "avg50": 7e5, "ratio20": 1.25},
    "range_52w": {"high": 2.7, "high_date": "2026-01-02", "low": 1.2, "low_date": "2026-04-01", "position_pct": 87.0},
    "box": {"high": 2.6, "low": 2.2, "sessions": 20},
    "ladder": {
        "above": [{"low": 2.60, "high": 2.62, "side": "resistance", "sources": ["20-session box high"],
                   "families": 1, "distance_atr": 1.1, "distance_pct": 4.4}],
        "at": [],
        "below": [{"low": 2.30, "high": 2.33, "side": "support", "sources": ["50-day SMA (rising)"],
                   "families": 1, "distance_atr": -1.9, "distance_pct": -7.4},
                  {"low": 2.15, "high": 2.20, "side": "support", "sources": ["swing low 12 Nov"],
                   "families": 1, "distance_atr": -3.2, "distance_pct": -13.0}],
    },
}


def _bars(today_closes, prior_days=3, start="10:00"):
    """5-minute ASX bars, tz-aware Sydney: `prior_days` full sessions, then today's bars."""
    frames = []
    for i, day in enumerate(pd.bdate_range(end="2026-12-03", periods=prior_days)):
        idx = pd.date_range(f"{day.date()} 10:00", f"{day.date()} 15:55", freq="5min", tz="Australia/Sydney")
        frames.append(pd.DataFrame({"open": 2.4, "high": 2.45, "low": 2.38, "close": 2.42, "volume": 1000.0}, index=idx))
    idx = pd.date_range(f"2026-12-04 {start}", periods=len(today_closes), freq="5min", tz="Australia/Sydney")
    closes = np.array(today_closes, dtype=float)
    frames.append(pd.DataFrame({"open": closes + 0.01, "high": closes + 0.02, "low": closes - 0.02,
                                "close": closes, "volume": 2000.0}, index=idx))
    return pd.concat(frames)


@pytest.fixture(autouse=True)
def no_ledger(monkeypatch):
    monkeypatch.setattr(swing_chat, "position_lines", lambda s: ["holding (portfolio ledger):", "  pankaj: 500 shares at an average cost of 2.1"])


def test_clock_reads_the_asx_phase_and_time_left():
    c = swing_chat.clock("BRE.AX", FRI_1407_SYD)
    assert c["phase"] == "continuous trading" and c["minutes_to_close"] == 113 and c["friday"]
    auction = swing_chat.clock("BRE.AX", datetime(2026, 12, 4, 5, 5, tzinfo=timezone.utc))   # 16:05
    assert "closing single price auction" in auction["phase"] and auction["minutes_to_close"] is None
    assert swing_chat.clock("BRE.AX", datetime(2026, 12, 5, 3, 0, tzinfo=timezone.utc))["phase"] == "closed (weekend)"


def test_clock_for_a_us_name_is_new_york_time():
    c = swing_chat.clock("AAPL", datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc))   # 10:00 New York
    assert c["phase"] == "the regular session" and c["minutes_to_close"] == 360
    assert swing_chat.clock("AAPL", datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc))["phase"].startswith("pre-market")


def test_intraday_reads_today_only_and_compares_volume_at_the_same_clock_time():
    day = swing_chat.intraday(_bars([2.48, 2.40, 2.31, 2.36]), "BRE.AX", FRI_1407_SYD)
    assert day["date"] == "2026-12-04" and day["bar_stamp"] == "10:15"
    assert day["open"] == pytest.approx(2.49) and day["last"] == pytest.approx(2.36)
    assert day["low"] == pytest.approx(2.29) and day["low_at"] == "10:10"
    assert day["high"] == pytest.approx(2.50) and day["high_at"] == "10:00"
    # 4 bars x 2000 today against 4 bars x 1000 by 10:15 on each earlier day.
    assert day["volume_vs_typical"] == 2.0 and day["prior_sessions"] == 3


def test_intraday_is_none_before_todays_first_bar():
    bars = _bars([2.4])
    assert swing_chat.intraday(bars[bars.index.date < pd.Timestamp("2026-12-04").date()], "BRE.AX", FRI_1407_SYD) is None


def test_ladder_position_names_the_neighbours_and_what_the_day_traded_into():
    lines = swing_chat.ladder_position(PROFILE, 2.36, day_low=2.29, day_high=2.50)
    text = "\n".join(lines)
    assert "nearest band above: 2.60-2.62 (20-session box high) -- +0.24, +2.4 ATR" in text
    assert "nearest band below: 2.30-2.33 (50-day SMA (rising)) -- -0.03, -0.3 ATR" in text
    assert "today's range traded into: 2.30-2.33 (50-day SMA (rising))" in text
    assert "inside the band 2.30-2.33" in "\n".join(swing_chat.ladder_position(PROFILE, 2.31))


def test_now_block_measures_against_the_plans_close_and_says_the_feed_is_late():
    text = "\n".join(swing_chat.now_lines("BRE.AX", PROFILE, now=FRI_1407_SYD,
                                          fetch=lambda s: _bars([2.48, 2.40, 2.31, 2.36])))
    assert "Fri 04 Dec 2026, 14:07 Sydney time; the market is in continuous trading" in text
    assert "1h 53m until continuous trading ends at 16:00 (then the closing auction)" in text
    assert "it is Friday" in text
    assert "about 20 minutes behind" in text
    # The plan is from the 3 Dec session, so its close is today's prior close.
    assert "last 2.36 (-5.60% on the prior close 2.50)" in text
    assert "2.0x the average traded by 10:15" in text
    assert "pankaj: 500 shares" in text


def test_now_block_without_bars_today_falls_back_to_the_plans_close():
    text = "\n".join(swing_chat.now_lines("BRE.AX", PROFILE, now=FRI_1407_SYD, fetch=lambda s: pd.DataFrame()))
    assert "no intraday bars for today yet; the latest close is the plan's 2.50 from 2026-12-03" in text


def test_now_block_survives_a_failed_feed():
    def boom(_):
        raise TimeoutError("feed down")

    text = "\n".join(swing_chat.now_lines("BRE.AX", PROFILE, now=FRI_1407_SYD, fetch=boom))
    assert "intraday bars unavailable (TimeoutError)" in text and "no intraday bars for today yet" not in text


def test_first_turn_carries_the_plan_and_follow_ups_only_now():
    plan = {"symbol": "BRE.AX", "session": "2026-12-03", "written_at": "2026-12-03T07:00:00+00:00",
            "text": "# BRE.AX | Nine green closes into the box high"}
    kw = dict(plan=plan, profile=PROFILE, market_name="the S&P/ASX 200", now=FRI_1407_SYD,
              fetch=lambda s: _bars([2.31, 2.36]))
    first = swing_chat.prompt("BRE.AX", "it fell to 2.31 but now 2.36", first_turn=True, **kw)
    assert "THE PLAN the user is reading" in first and "Nine green closes" in first
    assert "swing profile (daily, completed sessions through 2026-12-03)" in first
    assert first.index("NOW (") < first.index("it fell to 2.31")
    follow = swing_chat.prompt("BRE.AX", "and now?", first_turn=False, **kw)
    assert follow.startswith("NOW (") and "THE PLAN" not in follow and follow.endswith("and now?")


def test_route_prompt_uses_the_stored_plan(tmp_path, monkeypatch):
    store = SwingPlansDB(tmp_path / "plans.db")
    monkeypatch.setattr(swing_routes, "plans_db", store)
    monkeypatch.setattr(swing_chat, "_fetch_intraday", lambda s: pd.DataFrame())
    plan_id = store.add("BRE.AX", "# BRE.AX | Pulling back from the box high", PROFILE)
    by_id = _prompt(AskRequest(question="where are we?", mode="swing_chat", plan_id=plan_id))
    assert "Pulling back from the box high" in by_id and "against the S&P/ASX 200" in by_id
    # No id: the latest plan for the ticker.
    assert "Pulling back" in _prompt(AskRequest(question="q", mode="swing_chat", symbol="bre.ax"))


def test_the_bridge_has_a_swing_chat_system_prompt():
    prompt = claude_bridge._PROMPTS["swing_chat"]
    assert "chat under a swing plan" in prompt and "Prices the user reports are the latest" in prompt

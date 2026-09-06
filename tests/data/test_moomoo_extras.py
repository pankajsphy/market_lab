"""The watchlist rate limiter.

The gateway allows 10 "Get Watchlist Groups" calls per 30 seconds -- the only
numeric rate limit documented anywhere against this API -- and listing a normal
account's groups exceeds it on its own. These tests pin the pacing without
touching the network or actually sleeping.
"""

import pytest

from market_lab.data import moomoo_extras
from market_lab.data.moomoo_extras import (
    _WATCHLIST_CALLS_PER_WINDOW,
    _WATCHLIST_WINDOW_SECONDS,
    KlineQuota,
    MoomooExtras,
)


@pytest.fixture
def clock(monkeypatch):
    """A fake monotonic clock that only advances when something sleeps."""
    state = {"now": 1000.0, "slept": []}

    def sleep(seconds):
        state["slept"].append(seconds)
        state["now"] += seconds

    monkeypatch.setattr(moomoo_extras.time, "monotonic", lambda: state["now"])
    monkeypatch.setattr(moomoo_extras.time, "sleep", sleep)
    return state


def test_the_first_calls_of_a_window_do_not_wait(clock):
    extras = MoomooExtras()

    for _ in range(_WATCHLIST_CALLS_PER_WINDOW):
        extras._throttle_watchlist()

    assert clock["slept"] == []


def test_the_call_past_the_limit_waits_out_the_window(clock):
    extras = MoomooExtras()

    for _ in range(_WATCHLIST_CALLS_PER_WINDOW):
        extras._throttle_watchlist()
    extras._throttle_watchlist()

    assert len(clock["slept"]) == 1
    assert clock["slept"][0] == pytest.approx(_WATCHLIST_WINDOW_SECONDS, abs=1.0)


def test_the_window_is_rolling_not_a_reset(clock):
    """Clearing the record after one sleep would let the next batch burst out
    while the server still counted the previous one."""
    extras = MoomooExtras()

    for _ in range(_WATCHLIST_CALLS_PER_WINDOW * 3):
        extras._throttle_watchlist()

    # Three windows' worth of calls means two waits, not one.
    assert len(clock["slept"]) == 2
    assert len(extras._watchlist_calls) <= _WATCHLIST_CALLS_PER_WINDOW


def test_the_limit_is_held_below_the_documented_ceiling():
    """Pacing exactly at 10 still trips the server, whose window starts at a
    different instant from ours."""
    assert _WATCHLIST_CALLS_PER_WINDOW < 10


def test_kline_quota_reports_its_total():
    assert KlineQuota(used=4, remaining=296).total == 300


def test_calls_before_connecting_fail_loudly():
    with pytest.raises(RuntimeError, match="Not connected"):
        MoomooExtras().get_history_kl_quota()


def test_the_quota_helper_returns_none_when_the_gateway_is_absent(monkeypatch):
    """An ASX-only sweep needs no gateway, so "OpenD is not running" must be a
    reason to skip the pre-flight check rather than to abort the run."""
    def boom(*a, **k):
        raise ConnectionError("no gateway")

    monkeypatch.setattr(moomoo_extras, "OpenQuoteContext", boom)

    assert moomoo_extras.kline_quota_or_none() is None

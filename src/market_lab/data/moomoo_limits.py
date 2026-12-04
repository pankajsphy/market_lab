"""Rate limiting and subscription budgeting for the OpenD gateway.

Two scarce resources, both enforced server-side and both easy to exhaust
without noticing.

**Request rate.** Two numeric limits are known, both learned from the
gateway's own refusal text rather than from documentation:

- "Maximum 10 times per 30 seconds" for watchlist calls. `moomoo_extras` has
  paced itself against that since it was written; the rolling-window logic is
  lifted here verbatim so every other endpoint can use it too.
- "Maximum 30 times per 30 seconds" for short interest and daily short
  volume, measured 2026-10-12.
- "Maximum 60 times per 30 seconds" for historical candlesticks. Found the
  hard way: the Options page rendered three option rows by asking
  `list_holdings` for live closes on all fourteen open tickers, tripped this,
  and returned a 500 on a page that had nothing to do with equity prices.

Every other endpoint's real limit is still **unknown** -- see
`_DEFAULT_BUDGET`.

**Subscriptions.** `get_user_info` reports `sub_quota: 300` on this account,
and a subscription persists until it is explicitly dropped. `get_order_book`
and `get_rt_ticker` both require one, so a page that polls either will leak
the budget away over a session unless something tracks and evicts.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The one measured limit, from the gateway's own refusal message. Held one
# below the stated 10 because the server's window and ours do not start at the
# same instant, and pacing exactly at the limit still trips it.
WATCHLIST_BUDGET = (9, 30.0)

# UNVERIFIED -- guessed, not documented. moomoo publishes no per-endpoint rate
# limits and the gateway only complains for watchlist calls, so this is a
# conservative default rather than a measured one. It must not be cited as a
# known limit, and if an endpoint starts refusing, the fix is to measure that
# endpoint and give it its own entry -- not to nudge this number.
_DEFAULT_BUDGET = (9, 30.0)

# Measured, from "Maximum 60 times per 30 seconds". Held below the stated
# figure for the same reason as the watchlist budget: the server's window and
# ours do not start together.
KLINE_BUDGET = (55, 30.0)

# Measured 2026-10-12, both `get_short_interest` and `get_daily_short_volume`:
# 30 calls went through in ~7 s and the 31st was refused with "Maximum 30
# times per 30 seconds". Held two below for the same window-alignment reason.
SHORT_BUDGET = (28, 30.0)

# Measured 2026-10-12: `get_short_selling_rank` refused the 61st call in 15 s,
# "Maximum 60 times per 30 seconds". (`get_stock_basicinfo` answered 70 calls
# in 0.1 s with no refusal -- OpenD serves it locally -- so it is unbudgeted.)
SHORT_RANK_BUDGET = (55, 30.0)

_BUDGETS: dict[str, tuple[int, float]] = {
    "watchlist": WATCHLIST_BUDGET,
    "kline": KLINE_BUDGET,
    "short": SHORT_BUDGET,
    "short_rank": SHORT_RANK_BUDGET,
}


class RateLimiter:
    """A strict rolling window over the last `window_seconds`.

    The deque is pruned, never cleared. Clearing it would let the next N calls
    burst out immediately after one sleep while the server still counted the
    previous batch -- which is the failure this replaced.
    """

    def __init__(self, calls: int, window_seconds: float):
        self.calls = calls
        self.window_seconds = window_seconds
        self._times: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """Block until another call fits inside the window."""
        while True:
            with self._lock:
                now = time.monotonic()
                while self._times and now - self._times[0] >= self.window_seconds:
                    self._times.popleft()
                if len(self._times) < self.calls:
                    self._times.append(now)
                    return
                sleep_for = self.window_seconds - (now - self._times[0]) + 0.2
            time.sleep(sleep_for)

    def forget(self) -> None:
        """Drop the window after the server has refused us anyway.

        Only for the retry path: once the gateway says "high frequency" our
        model of its window is already wrong, so waiting a full window and
        starting fresh is more honest than pruning.
        """
        with self._lock:
            self._times.clear()


_limiters: dict[str, RateLimiter] = {}
_limiters_lock = threading.Lock()


def limiter(endpoint_family: str) -> RateLimiter:
    """The shared limiter for an endpoint family, created on first use."""
    with _limiters_lock:
        found = _limiters.get(endpoint_family)
        if found is None:
            calls, window = _BUDGETS.get(endpoint_family, _DEFAULT_BUDGET)
            found = RateLimiter(calls, window)
            _limiters[endpoint_family] = found
        return found


def is_rate_limited(error: object) -> bool:
    """Whether a gateway error is a rate-limit refusal rather than a failure.

    Matched on the message because that is all the gateway gives -- there is
    no error code for it.
    """
    return "high frequency" in str(error).lower()


# ----------------------------------------------------------- subscriptions
@dataclass(frozen=True)
class Subscription:
    code: str
    subtype: str


class SubscriptionLedger:
    """LRU over live subscriptions, bounded well under the account's quota.

    `sub_quota` is 300 here, but the budget defaults far below it: this
    process is not the only consumer of the account's quota, and a runaway
    page is much cheaper to bound than to diagnose. Eviction calls back into
    the caller's unsubscribe rather than importing the SDK, so this stays
    testable without a gateway.
    """

    def __init__(self, budget: int = 60):
        self.budget = budget
        self._live: OrderedDict[Subscription, float] = OrderedDict()
        self._lock = threading.Lock()

    def note(self, code: str, subtype: str, unsubscribe) -> None:
        """Record a subscription, evicting the oldest if over budget."""
        key = Subscription(code=code, subtype=subtype)
        with self._lock:
            self._live.pop(key, None)
            self._live[key] = time.monotonic()
            over = len(self._live) - self.budget
            evicting = [k for k, _ in list(self._live.items())[:over]] if over > 0 else []
            for k in evicting:
                self._live.pop(k, None)

        # Outside the lock: unsubscribe talks to the gateway and can block.
        for k in evicting:
            try:
                unsubscribe(k.code, k.subtype)
            except Exception:
                logger.exception("failed to release subscription %s %s", k.code, k.subtype)

    def release(self, code: str, subtype: str) -> None:
        with self._lock:
            self._live.pop(Subscription(code=code, subtype=subtype), None)

    def clear(self) -> None:
        """Forget every subscription -- the gateway session that held them is gone."""
        with self._lock:
            self._live.clear()

    def live(self) -> list[Subscription]:
        with self._lock:
            return list(self._live)

    def __len__(self) -> int:
        with self._lock:
            return len(self._live)

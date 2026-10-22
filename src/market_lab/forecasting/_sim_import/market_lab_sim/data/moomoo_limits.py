"""Rolling request limits adapted from market_lab; budgets are per process."""
from __future__ import annotations
import threading
import time
from collections import deque
_BUDGETS = {"kline": (50, 30.0), "options": (9, 30.0), "snapshot": (9, 30.0)}
_DEFAULT_BUDGET = (9, 30.0)
_limiters = {}
_limiters_lock = threading.Lock()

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

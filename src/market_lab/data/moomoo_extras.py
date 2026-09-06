"""OpenD calls beyond OHLCV: quota, watchlist groups, market state, capital flow.

`moomoo_client.MoomooClient` covers what the charts need -- klines, quotes,
snapshots. The gateway serves a good deal more that nothing in this repo asked
for until now:

- **`get_history_kl_quota`** is the pre-flight check the probability sweep
  needs. A 63-ticker intraday sweep pulls thousands of bars per name against a
  daily historical-K-line quota, and finding out it ran dry halfway through is
  worse than not starting.
- **`get_user_security_group` / `get_user_security`** are the account's real
  watchlist groups, which is where `config/watchlist.csv` can be seeded from
  rather than hand-maintained.
- **`get_market_state`** answers "is this market open right now", which matters
  before acting on an intraday scan.
- **`get_capital_flow` / `get_capital_distribution`** are context columns.

Follows `MoomooClient`'s context-manager style, and takes the same view of
errors: a failed call raises rather than returning a sentinel, so a caller
cannot mistake "the gateway is down" for "there is nothing to report".
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

import pandas as pd
from moomoo import RET_OK, OpenQuoteContext, UserSecurityGroupType

# Observed against the live gateway, and the only numeric rate limit documented
# anywhere in this codebase: "Get Watchlist Groups request failed due to high
# frequency. Maximum 10 times per 30 seconds." Listing an account's groups
# trips it immediately (this account has 23), so the calls are throttled here
# rather than left to fail and be reported as an empty group.
# Held one below the stated 10, because the server's window and ours do not
# start at the same instant and pacing exactly at the limit still trips it.
_WATCHLIST_CALLS_PER_WINDOW = 9
_WATCHLIST_WINDOW_SECONDS = 30.0


@dataclass(frozen=True)
class KlineQuota:
    used: int
    remaining: int

    @property
    def total(self) -> int:
        return self.used + self.remaining


class MoomooExtras:
    """Thin wrapper over the OpenD calls `MoomooClient` doesn't cover.

    Separate from `MoomooClient` on purpose: that class is the OHLCV path every
    chart and backtest depends on, and is not the place to grow an API surface
    that only a couple of scripts use.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 11111):
        self.host = host
        self.port = port
        self.quote_ctx: OpenQuoteContext | None = None
        self._watchlist_calls: deque[float] = deque()

    def __enter__(self) -> "MoomooExtras":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def connect(self) -> None:
        self.quote_ctx = OpenQuoteContext(host=self.host, port=self.port)

    def close(self) -> None:
        if self.quote_ctx:
            self.quote_ctx.close()
            self.quote_ctx = None

    def _require_ctx(self) -> OpenQuoteContext:
        if not self.quote_ctx:
            raise RuntimeError("Not connected. Call connect() or use `with MoomooExtras() as m:`.")
        return self.quote_ctx

    def get_history_kl_quota(self) -> KlineQuota:
        """How much of today's historical-K-line quota is left.

        The only quota signal the gateway exposes. Check it before a batch
        sweep: running out mid-run leaves a half-measured table whose gaps look
        like setups that found nothing.
        """
        ctx = self._require_ctx()
        ret, data = ctx.get_history_kl_quota(get_detail=False)
        if ret != RET_OK:
            raise RuntimeError(f"get_history_kl_quota failed: {data}")

        used, remaining = data[0], data[1]
        return KlineQuota(used=int(used), remaining=int(remaining))

    def get_watchlist_groups(self, group_type: str = "ALL") -> pd.DataFrame:
        """The account's watchlist groups.

        Args:
            group_type: "ALL", "CUSTOM" (groups you made) or "SYSTEM"
                (the built-in market groups).
        """
        ctx = self._require_ctx()
        self._throttle_watchlist()  # charged against the same budget as get_watchlist
        ret, data = ctx.get_user_security_group(group_type=getattr(UserSecurityGroupType, group_type.upper()))
        if ret != RET_OK:
            raise RuntimeError(f"get_user_security_group failed: {data}")
        return data

    def _throttle_watchlist(self) -> None:
        """Block until another watchlist call fits inside the rate limit.

        A strict rolling window: the limit counts every call in the trailing 30
        seconds, so the deque is pruned rather than cleared. Clearing it would
        let the next ten calls burst out immediately after one sleep, while the
        server still counted the previous batch.
        """
        while True:
            now = time.monotonic()
            while self._watchlist_calls and now - self._watchlist_calls[0] >= _WATCHLIST_WINDOW_SECONDS:
                self._watchlist_calls.popleft()

            if len(self._watchlist_calls) < _WATCHLIST_CALLS_PER_WINDOW:
                break

            time.sleep(_WATCHLIST_WINDOW_SECONDS - (now - self._watchlist_calls[0]) + 0.2)

        self._watchlist_calls.append(time.monotonic())

    def get_watchlist(self, group_name: str) -> pd.DataFrame:
        """The securities in one watchlist group.

        Throttled: the gateway allows 10 of these per 30 seconds, and listing
        every group of a normal account exceeds that on its own.
        """
        ctx = self._require_ctx()
        for attempt in range(2):
            self._throttle_watchlist()
            ret, data = ctx.get_user_security(group_name)
            if ret == RET_OK:
                return data
            # The throttle paces us, but the server's window is its own; on the
            # one error it is worth retrying, wait the window out and try again.
            if "high frequency" in str(data) and attempt == 0:
                time.sleep(_WATCHLIST_WINDOW_SECONDS)
                self._watchlist_calls.clear()
                continue
            raise RuntimeError(f"get_user_security({group_name!r}) failed: {data}")
        return data

    def get_market_state(self, codes: list[str]) -> pd.DataFrame:
        """Trading state per symbol, e.g. MORNING / CLOSED / AFTER_HOURS_END."""
        ctx = self._require_ctx()
        ret, data = ctx.get_market_state(codes)
        if ret != RET_OK:
            raise RuntimeError(f"get_market_state failed: {data}")
        return data

    def get_capital_flow(self, code: str) -> pd.DataFrame:
        """Money in and out for one symbol, including the main-force split."""
        ctx = self._require_ctx()
        ret, data = ctx.get_capital_flow(code)
        if ret != RET_OK:
            raise RuntimeError(f"get_capital_flow({code!r}) failed: {data}")
        return data

    def get_capital_distribution(self, code: str) -> pd.DataFrame:
        """Capital in/out bucketed by order size (super, big, mid, small)."""
        ctx = self._require_ctx()
        ret, data = ctx.get_capital_distribution(code)
        if ret != RET_OK:
            raise RuntimeError(f"get_capital_distribution({code!r}) failed: {data}")
        return data


def kline_quota_or_none(host: str = "127.0.0.1", port: int = 11111) -> KlineQuota | None:
    """`get_history_kl_quota`, or None when the gateway isn't reachable.

    The convenience form for a pre-flight check: a sweep of ASX names through
    yfinance needs no gateway at all, so "OpenD is not running" must be a
    reason to skip the check rather than to abort the run.
    """
    try:
        with MoomooExtras(host=host, port=port) as extras:
            return extras.get_history_kl_quota()
    except Exception:
        return None

"""Thin wrapper around the moomoo-api SDK for connecting to a local OpenD gateway.

This talks directly to OpenD (the same gateway the moomoo-api-mcp server uses),
so it requires:
  1. Moomoo OpenD running and logged in on this machine.
  2. OpenD's listening port reachable (default 127.0.0.1:11111).
  3. `pip install -r requirements.txt` run in this folder.

Usage:
    from market_lab.data.moomoo_client import MoomooClient

    with MoomooClient() as client:
        quotes = client.get_stock_quote(["US.AAPL"])
        klines = client.get_historical_klines("US.AAPL", max_count=180)
"""

from __future__ import annotations

import datetime as dt
import math
import time

import pandas as pd
from moomoo import AuType, KLType, OpenQuoteContext, RET_OK, SubType

from market_lab.core.ktypes import MINUTES_PER_BAR
from market_lab.data.moomoo_limits import is_rate_limited, limiter

# Rough US-equities trading calendar, used only to estimate how many calendar
# days back to look for a given bar count when no explicit `start` is given
# (see _estimate_calendar_days). Deliberately conservative (fewer trading
# minutes/days than reality) so the estimate errs short rather than long --
# see that function's docstring for why erring long is the failure mode to avoid.
_TRADING_MINUTES_PER_DAY = 6.5 * 60
_TRADING_DAYS_PER_WEEK = 5


# A refusal means our model of the server's window is already wrong, so wait
# out a whole window before the one retry.
_KLINE_REFUSAL_WAIT_SECONDS = 31.0


def _paced_history_kline(ctx, **kwargs):
    """`request_history_kline` under the shared, measured candlestick budget.

    Every caller in this process -- scheduled tasks, briefs, the portfolio and
    chart pages -- draws from one 60-per-30s allowance. Unpaced, a background
    task could spend it and the next page load got "high frequency" back as a
    500. One refusal is retried after a full window.
    """
    pace = limiter("kline")
    for attempt in range(2):
        pace.acquire()
        ret, data, key = ctx.request_history_kline(**kwargs)
        if ret == RET_OK or attempt or not is_rate_limited(data):
            return ret, data, key
        pace.forget()
        time.sleep(_KLINE_REFUSAL_WAIT_SECONDS)
    raise AssertionError("unreachable")


def _estimate_calendar_days(ktype: str, max_count: int) -> int:
    """Estimate how many calendar days back to look for roughly `max_count`
    bars of `ktype`, ending "today".

    Moomoo's `request_history_kline` paginates *forward* from `start` (or
    the earliest cached bar, if `start` is also omitted) -- it does not
    paginate backward from `end`. So a request with only `max_count` set
    can return an arbitrary *old* window if more than `max_count` bars
    exist in the full cached history, instead of the most recent ones.

    The fix is to always pass an explicit `start`, estimated from this
    function. It errs toward too *short* a window: erring short is safe (it
    just returns fewer bars than asked for, still ending at `end`); erring
    long reproduces the original bug (more than `max_count` real bars would
    fall inside the window, so the API truncates from `start` forward again,
    short of `end`). get_historical_klines()'s caller retries with a wider
    window if a short estimate happens to land entirely on a weekend/holiday
    gap (a real risk for fine intraday ktypes, where the estimated window
    can be just a day or two).
    """
    minutes_per_bar = MINUTES_PER_BAR.get(ktype, 1440)
    if minutes_per_bar >= 1440:
        # Day-or-coarser: bars land on trading days, ~5/7 of calendar days.
        calendar_days = max_count * (minutes_per_bar / 1440) * (7 / _TRADING_DAYS_PER_WEEK)
    else:
        trading_days = max_count * minutes_per_bar / _TRADING_MINUTES_PER_DAY
        calendar_days = trading_days * (7 / _TRADING_DAYS_PER_WEEK)

    return max(math.ceil(calendar_days), 1)


# Sub-daily ktypes. Extended hours is meaningful only on these: measured
# against the gateway, `extended_time=True` leaves a daily bar byte-identical.
_INTRADAY_KTYPES = {
    "K_1M", "K_3M", "K_5M", "K_10M", "K_15M", "K_30M", "K_60M",
    "K_120M", "K_180M", "K_240M",
}


def _session_kwargs(ktype: str, session: str) -> dict:
    """The `request_history_kline` kwargs for a session, with the daily guard.

    Regular hours passes nothing at all, so every call made before this
    parameter existed produces a byte-identical request.
    """
    normalised = (session or "rth").lower()
    if normalised == "rth":
        return {}
    if normalised != "eth":
        raise ValueError(f"session must be 'rth' or 'eth', not {session!r}")
    if ktype not in _INTRADAY_KTYPES:
        raise ValueError(
            f"session='eth' is meaningless on {ktype}: extended hours leave a "
            "daily-or-coarser bar unchanged, so this would quietly return "
            "regular-hours data to a caller who asked for extended"
        )

    from moomoo import Session

    return {"extended_time": True, "session": Session.ETH}


class MoomooClient:
    """Small convenience client wrapping OpenQuoteContext."""

    def __init__(self, host: str | None = None, port: int | None = None):
        # None means "whichever OpenD is up" (data.gateway.quote_endpoint),
        # resolved at connect time; an explicit host/port is used as given.
        self._auto = host is None or port is None
        self.host = host
        self.port = port
        self.quote_ctx: OpenQuoteContext | None = None

    def __enter__(self) -> "MoomooClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def connect(self) -> None:
        # The SDK would retry a dead gateway until each request times out; ask first.
        from market_lab.data.gateway import require

        if self._auto:
            from market_lab.data.gateway import require_quote

            self.host, self.port = require_quote()
        else:
            require(self.host, self.port)
        self.quote_ctx = OpenQuoteContext(host=self.host, port=self.port)

    def close(self) -> None:
        if self.quote_ctx:
            self.quote_ctx.close()
            self.quote_ctx = None

    def _require_ctx(self) -> OpenQuoteContext:
        if not self.quote_ctx:
            raise RuntimeError("Not connected. Call connect() or use `with MoomooClient() as c:`.")
        return self.quote_ctx

    def get_stock_quote(self, codes: list[str]) -> list[dict]:
        """Real-time quote(s) for one or more codes, e.g. ['US.AAPL']."""
        ctx = self._require_ctx()

        ret, err = ctx.subscribe(codes, [SubType.QUOTE], subscribe_push=False)
        if ret != RET_OK:
            raise RuntimeError(f"subscribe failed: {err}")

        ret, data = ctx.get_stock_quote(codes)
        if ret != RET_OK:
            raise RuntimeError(f"get_stock_quote failed: {data}")

        return data.to_dict("records")

    def get_historical_klines(
        self,
        code: str,
        ktype: str = "K_DAY",
        start: str | None = None,
        end: str | None = None,
        max_count: int = 180,
        autype: str = "QFQ",
        session: str = "rth",
    ) -> pd.DataFrame:
        """Historical candlesticks as a DataFrame indexed by date.

        Args:
            code: e.g. 'US.AAPL'.
            ktype: K_1M, K_5M, K_15M, K_30M, K_60M, K_DAY, K_WEEK, K_MON, etc.
            start/end: 'YYYY-MM-DD'. If `start` is omitted, one is estimated
                from `max_count` so the window still ends at the most recent
                available bar (see _estimate_calendar_days) -- Moomoo's API
                paginates *forward* from `start`, not backward from `end`,
                so leaving `start` unset can otherwise return an arbitrary
                old window instead of the latest `max_count` bars. Pass
                `start` explicitly for an exact historical range instead.
            max_count: max number of bars to return.
            autype: QFQ (forward-adjusted), HFQ (backward-adjusted), or NONE.
            session: "rth" (regular hours, the default and byte-identical to
                every call made before this existed) or "eth" (US extended
                hours, 04:05-20:00 rather than 09:30-16:00 -- measured at
                2.5x the bars on a 15-minute frame).

                **Refused on daily and coarser.** Measured against the
                gateway: `extended_time=True` leaves a daily bar's OHLCV
                byte-identical, so it would silently return regular-hours
                data to a caller who explicitly asked for extended. Someone
                comparing "RTH daily" against "ETH daily" would be comparing
                a frame with itself and concluding extended hours change
                nothing.
        """
        ctx = self._require_ctx()

        session_kwargs = _session_kwargs(ktype, session)
        ktype_enum = getattr(KLType, ktype, KLType.K_DAY)
        autype_enum = getattr(AuType, autype, AuType.QFQ)

        if start is not None:
            ret, data, _ = _paced_history_kline(
                ctx, code=code, start=start, end=end, ktype=ktype_enum, autype=autype_enum, max_count=max_count,
                **session_kwargs,
            )
            if ret != RET_OK:
                raise RuntimeError(f"request_history_kline failed: {data}")
            df = data.copy()
            df["time_key"] = pd.to_datetime(df["time_key"])
            df = df.set_index("time_key").sort_index()
            df.index.name = "date"
            return df

        # `end=None` only resolves to "today" when `start` is *also* None --
        # as soon as `start` is explicit (below), an unset `end` silently
        # resolves to something else (observed: an old, unrelated date). So
        # both must be explicit once we're computing `start` ourselves.
        end = end or dt.date.today().isoformat()
        end_date = dt.date.fromisoformat(end)
        fetch_max_count = max_count * 3  # safety margin -- see _estimate_calendar_days

        days_back = _estimate_calendar_days(ktype, max_count)
        data = None
        for attempt in range(4):
            start = (end_date - dt.timedelta(days=days_back)).isoformat()
            ret, data, _ = _paced_history_kline(
                ctx, code=code, start=start, end=end, ktype=ktype_enum, autype=autype_enum, max_count=fetch_max_count,
                **session_kwargs,
            )
            if ret != RET_OK:
                raise RuntimeError(f"request_history_kline failed: {data}")
            if len(data) >= min(max_count, 5) or attempt == 3:
                break
            days_back *= 3  # likely landed entirely on a weekend/holiday gap -- widen and retry

        df = data.copy()
        df["time_key"] = pd.to_datetime(df["time_key"])
        df = df.set_index("time_key").sort_index()
        df.index.name = "date"
        return df.tail(max_count)

    def get_market_snapshot(self, codes: list[str]) -> list[dict]:
        """Batch snapshot for up to 400 codes, no subscription required."""
        ctx = self._require_ctx()

        ret, data = ctx.get_market_snapshot(codes)
        if ret != RET_OK:
            raise RuntimeError(f"get_market_snapshot failed: {data}")

        return data.to_dict("records")

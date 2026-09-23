"""Single OHLCV entrypoint that routes each symbol to the right data source.

Encodes, in one place, a rule that previously existed only ad-hoc (verified
independently in both `vp_playbook` and the `finance` ASX research code):
this account's Moomoo/Futu OpenD gateway serves US/HK/CN markets but *not*
ASX -- `MoomooClient(...).quote_ctx.get_global_state()` lists `market_us`,
`market_hk`, `market_sh`, `market_sz` (+ futures), with no `market_au` key
at all. So AU/ASX symbols are routed to `yfinance_source` instead; every
other supported market goes through OpenD.
"""

from __future__ import annotations

import datetime as dt
import warnings
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError

import pandas as pd

from market_lab.core.ktypes import estimate_bar_count, resolve_ktype
from market_lab.data.moomoo_client import MoomooClient
from market_lab.data.yfinance_source import default_timezone, fetch_ohlcv as fetch_from_yfinance, resample_ohlcv

# Market prefixes this account's OpenD gateway can actually serve.
OPEND_SUPPORTED_MARKETS = {"US", "HK", "SH", "SZ"}

# Default bound for `get_ohlcv_with_timeout` -- matches the timeout every
# call site had settled on independently before this was extracted.
DEFAULT_OHLCV_TIMEOUT_SECONDS = 15


class OhlcvTimeoutError(TimeoutError):
    """`get_ohlcv` didn't return within the requested timeout."""

# yfinance has no native "4h" interval -- these ktypes are fetched at a finer
# native interval and resampled up.
_YFINANCE_INTERVAL = {
    "daily": "1d", "1d": "1d",
    "4h": "60m",
    "1h": "60m", "60m": "60m",
    "30min": "30m", "30m": "30m",
    "15min": "15m", "15m": "15m",
    "5min": "5m", "5m": "5m",
    "1min": "1m", "1m": "1m",
}
_RESAMPLE_TO = {"4h": "4h"}

# yfinance serves intraday history only inside a fixed trailing window, and
# an over-long request fails the *whole* download -- returning an empty frame
# with the reason on stderr rather than raising. So the lookback is clamped
# here instead of being discovered as "no data". Measured against the live
# API (the boundaries are exclusive: a 60-day 5m request is rejected, 55 works;
# an 8-day 1m request is rejected, 6 works):
#
#   1m   -> ~5 sessions      5m/15m/30m -> ~40 sessions      60m -> ~500 sessions
_YFINANCE_MAX_LOOKBACK_DAYS = {
    "1m": 7,
    "5m": 55, "15m": 55, "30m": 55,
    "60m": 729,
}

# Headroom on the bar-count estimate handed to OpenD, so a market with a
# longer session than the estimator assumes still gets its whole window.
_MAX_COUNT_HEADROOM = 1.5
_MAX_COUNT_FLOOR = 180  # MoomooClient's own default -- never ask for less


# An extended-hours session runs 04:05-20:00, about 2.45x the regular 6.5
# hours. Measured: the same five-day 15-minute window returns 130 bars at
# regular hours and 320 extended.
_ETH_BAR_MULTIPLIER = 2.5


def _opend_max_count(ktype: str, lookback_days: int, session: str = "rth") -> int:
    """How many bars to let OpenD return for a `lookback_days` window.

    `MoomooClient.get_historical_klines` defaults to `max_count=180` and
    Moomoo paginates *forward* from `start`, so a router request that
    doesn't set this gets the *oldest* 180 bars of the window -- a daily
    frame ending 15 months ago rather than yesterday. That silent staleness
    is what `ticker-analysis` reports as its "!! STALE DATA" warning.

    `estimate_bar_count` counts *regular* sessions, so an extended-hours
    request needs the allowance scaled or it is truncated to a regular-hours
    number of bars -- the same silent-truncation failure in a new place, and
    one that looks like "extended hours returned nothing extra".
    """
    estimated = estimate_bar_count(resolve_ktype(ktype), lookback_days)
    if (session or "rth").lower() != "rth":
        estimated *= _ETH_BAR_MULTIPLIER
    return max(int(estimated * _MAX_COUNT_HEADROOM), _MAX_COUNT_FLOOR)


def max_lookback_days(market: str, ktype: str) -> int | None:
    """The longest `lookback_days` this market/ktype pair can actually serve,
    or None when it isn't bounded by the source.

    Only the yfinance path is bounded -- OpenD serves months of intraday
    history for the markets it covers. `market_lab.horizons` uses this to
    degrade an intraday horizon on an ASX name rather than silently
    measuring a setup over an empty frame.
    """
    if market.upper() in OPEND_SUPPORTED_MARKETS:
        return None
    return _YFINANCE_MAX_LOOKBACK_DAYS.get(_YFINANCE_INTERVAL.get(ktype, ktype))


def clamp_yfinance_lookback(interval: str, lookback_days: int) -> int:
    """`lookback_days`, reduced to what yfinance will actually serve for
    `interval`. Warns when it bites, since the caller asked for more history
    than the result can possibly contain.
    """
    cap = _YFINANCE_MAX_LOOKBACK_DAYS.get(interval)
    if cap is None or lookback_days <= cap:
        return lookback_days

    warnings.warn(
        f"yfinance serves at most ~{cap} days of {interval} bars; "
        f"clamping the requested {lookback_days}-day lookback to {cap}.",
        stacklevel=3,
    )
    return cap


def market_of(symbol: str) -> str:
    """The market prefix for `symbol` -- from an explicit `US.AAPL`-style
    code, or guessed from a bare/`.AX`-style ticker (default: "US").
    """
    if "." in symbol:
        prefix, rest = symbol.split(".", 1)
        if prefix.upper() in OPEND_SUPPORTED_MARKETS:
            return prefix.upper()
        if prefix.upper() == "AU" or rest.upper() == "AX":
            return "AU"
    if symbol.upper().endswith(".AX"):
        return "AU"
    return "US"


def _to_futu_code(symbol: str, market: str) -> str:
    if "." in symbol and symbol.split(".", 1)[0].upper() == market:
        return symbol
    return f"{market}.{symbol}"


def _to_yfinance_symbol(symbol: str, market: str) -> str:
    if market == "AU" and not symbol.upper().endswith(".AX"):
        bare = symbol.split(".", 1)[-1] if "." in symbol else symbol
        return f"{bare}.AX"
    return symbol


def get_ohlcv(
    symbol: str,
    *,
    ktype: str = "daily",
    lookback_days: int = 365,
    end: dt.date | None = None,
    session: str = "rth",
) -> pd.DataFrame:
    """Fetch OHLCV bars for `symbol`, routing to OpenD or yfinance automatically.

    Args:
        symbol: bare/`.AX`-style ticker ("AAPL", "KCN.AX") or an explicit
            Futu-qualified code ("US.AAPL", "AU.KCN").
        session: "rth" (default, byte-identical to every call made before
            this existed) or "eth" for US extended hours. OpenD markets only
            -- yfinance has no equivalent, so an AU symbol asking for "eth"
            gets regular hours and a warning rather than an error, matching
            how `max_lookback_days` already degrades.
        ktype: "daily"/"4h"/"1h"/"30min"/"15min"/"5min" (or a native
            Moomoo `K_*` name, for the OpenD path).
        lookback_days: calendar days back from `end` (default: today).

    Returns:
        DataFrame with a DatetimeIndex and open/high/low/close/volume
        columns, empty if nothing was returned.
    """
    market = market_of(symbol)
    end = end or dt.date.today()

    if market in OPEND_SUPPORTED_MARKETS:
        start = end - dt.timedelta(days=lookback_days)
        code = _to_futu_code(symbol, market)
        client = MoomooClient()
        try:
            client.connect()
            return client.get_historical_klines(
                code,
                ktype=resolve_ktype(ktype),
                start=start.isoformat(),
                end=end.isoformat(),
                max_count=_opend_max_count(ktype, lookback_days, session),
                session=session,
            )
        finally:
            client.close()

    # Fall back to yfinance for markets OpenD can't serve on this account.
    # It has no extended-hours feed, so an "eth" request degrades to regular
    # hours with a warning rather than raising -- the same posture
    # `clamp_yfinance_lookback` takes when a window is too long for it.
    if (session or "rth").lower() != "rth":
        warnings.warn(
            f"{symbol} routes to yfinance, which serves no extended-hours "
            f"bars; returning regular hours instead.",
            stacklevel=2,
        )
    yf_symbol = _to_yfinance_symbol(symbol, market)
    interval = _YFINANCE_INTERVAL.get(ktype, ktype)
    start = end - dt.timedelta(days=clamp_yfinance_lookback(interval, lookback_days))
    df = fetch_from_yfinance(
        yf_symbol,
        start=start.isoformat(),
        end=(end + dt.timedelta(days=1)).isoformat(),
        interval=interval,
        tz=default_timezone(yf_symbol),
    )
    resample_to = _RESAMPLE_TO.get(ktype)
    if resample_to and not df.empty:
        df = resample_ohlcv(df, resample_to)
    return df


def run_with_timeout(func, *args, timeout_seconds: float = DEFAULT_OHLCV_TIMEOUT_SECONDS, **kwargs):
    """Run `func(*args, **kwargs)` in a worker thread, bounded by
    `timeout_seconds`.

    Factored out of what used to be `dashboard_api.chart_service`'s
    private `_fetch_ohlcv_with_timeout` -- the OpenD/Futu client
    `get_ohlcv` routes through for US/HK/CN symbols retries its own
    connection with no timeout, so a stuck gateway would otherwise hang
    whatever called it indefinitely. This bounds the wait and fails
    loudly with `OhlcvTimeoutError` instead. Takes the callable as an
    argument (rather than being OHLCV-specific) so callers can pass their
    own -- e.g. an already-monkeypatched `get_ohlcv` reference in tests.

    Caveat: Python can't forcibly kill a running thread, so a timed-out
    connection attempt keeps retrying in the background even after this
    returns -- this stops the *caller* from hanging, not the underlying
    retry loop. A real fix belongs in `moomoo_client` itself.

    The pool is shut down with `wait=False`, and that is load-bearing rather
    than a micro-optimisation. Using the executor as a context manager --
    which this did -- makes `__exit__` call `shutdown(wait=True)`, so the
    `with` block blocks until the abandoned worker finishes and the timeout
    bounds nothing at all. Measured: a 12s budget around an unreachable news
    endpoint took 30s to return, because the worker's own retries ran to
    completion first.

    A stranded worker still keeps a non-daemon thread alive, so a short-lived
    *script* can pause at exit waiting for it. A long-running server does not
    care; that is the trade for a timeout that actually times out.
    """
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(func, *args, **kwargs)
    try:
        return future.result(timeout=timeout_seconds)
    except FutureTimeoutError as exc:
        raise OhlcvTimeoutError(f"Timed out after {timeout_seconds}s") from exc
    finally:
        pool.shutdown(wait=False)


def get_ohlcv_with_timeout(
    symbol: str,
    *,
    ktype: str = "daily",
    lookback_days: int = 365,
    end: dt.date | None = None,
    timeout_seconds: float = DEFAULT_OHLCV_TIMEOUT_SECONDS,
) -> pd.DataFrame:
    """`get_ohlcv`, bounded by `timeout_seconds` -- see `run_with_timeout`."""
    try:
        return run_with_timeout(
            get_ohlcv, symbol, ktype=ktype, lookback_days=lookback_days, end=end,
            timeout_seconds=timeout_seconds,
        )
    except OhlcvTimeoutError as exc:
        raise OhlcvTimeoutError(
            f"Timed out fetching data for {symbol!r} after {timeout_seconds}s -- "
            "if this is a NASDAQ/US symbol, check that the Moomoo/Futu OpenD gateway is running."
        ) from exc

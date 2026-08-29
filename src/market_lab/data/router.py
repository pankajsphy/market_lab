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
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError

import pandas as pd

from market_lab.core.ktypes import resolve_ktype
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
) -> pd.DataFrame:
    """Fetch OHLCV bars for `symbol`, routing to OpenD or yfinance automatically.

    Args:
        symbol: bare/`.AX`-style ticker ("AAPL", "KCN.AX") or an explicit
            Futu-qualified code ("US.AAPL", "AU.KCN").
        ktype: "daily"/"4h"/"1h"/"30min"/"15min"/"5min" (or a native
            Moomoo `K_*` name, for the OpenD path).
        lookback_days: calendar days back from `end` (default: today).

    Returns:
        DataFrame with a DatetimeIndex and open/high/low/close/volume
        columns, empty if nothing was returned.
    """
    market = market_of(symbol)
    end = end or dt.date.today()
    start = end - dt.timedelta(days=lookback_days)

    if market in OPEND_SUPPORTED_MARKETS:
        code = _to_futu_code(symbol, market)
        client = MoomooClient()
        try:
            client.connect()
            return client.get_historical_klines(
                code, ktype=resolve_ktype(ktype), start=start.isoformat(), end=end.isoformat()
            )
        finally:
            client.close()

    # Fall back to yfinance for markets OpenD can't serve on this account.
    yf_symbol = _to_yfinance_symbol(symbol, market)
    interval = _YFINANCE_INTERVAL.get(ktype, ktype)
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
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(func, *args, **kwargs)
        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeoutError as exc:
            raise OhlcvTimeoutError(f"Timed out after {timeout_seconds}s") from exc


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

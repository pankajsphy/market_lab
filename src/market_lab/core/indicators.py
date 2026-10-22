"""Simple technical indicator helpers used by analyze.py.

These operate on a pandas DataFrame with a 'close' column (and optionally
'high'/'low'/'volume'), such as the ones returned by
MoomooClient.get_historical_klines().
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd


def sma(series: pd.Series, window: int) -> pd.Series:
    """Simple moving average."""
    return series.rolling(window=window, min_periods=window).mean()


def ema(series: pd.Series, span: int) -> pd.Series:
    """Exponential moving average."""
    return series.ewm(span=span, adjust=False).mean()


def rsi(series: pd.Series, window: int = 14) -> pd.Series:
    """Relative Strength Index (Wilder's smoothing)."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))
    # Where avg_loss is 0 and avg_gain > 0, RSI is 100.
    result = result.where(avg_loss != 0, 100.0)
    # No gains *and* no losses -- a flat window -- is neutral, not maximally
    # overbought. (Upstreamed from market_lab_sim, which corrected it.)
    result = result.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return result


def macd(
    series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    """MACD: fast EMA minus slow EMA, plus a signal line and histogram.

    Returns a DataFrame (same index as `series`) with columns:
        'macd'      — fast EMA - slow EMA
        'signal'    — EMA of the macd line
        'histogram' — macd - signal
    """
    macd_line = ema(series, fast) - ema(series, slow)
    signal_line = ema(macd_line, signal)
    histogram = macd_line - signal_line
    return pd.DataFrame({"macd": macd_line, "signal": signal_line, "histogram": histogram})


def obv(df: pd.DataFrame) -> pd.Series:
    """On-Balance Volume: a running total of volume signed by the close.

    The whole day's volume is added when the close rose and subtracted when
    it fell, on the argument that a bar's direction says which side was in
    control of all of it. Crude by construction -- a bar that closes up a
    tick counts the same as one that closes up ten percent -- which is why it
    is read for *divergence against price* rather than for its level.

    Distinct from `cumulative_volume_delta`, which signs by where the close
    sat inside the bar's range rather than by direction alone.
    """
    direction = np.sign(df["close"].diff()).fillna(0.0)
    return (direction * df["volume"]).cumsum().rename("obv")


def stochastic(df: pd.DataFrame, k: int = 14, d: int = 3) -> pd.DataFrame:
    """Stochastic oscillator: where the close sits in its recent range.

    Returns a DataFrame with columns:
        'k' -- the raw %K, 0..100, where 100 is the top of the `k`-bar range
        'd' -- %D, a `d`-bar mean of %K

    A flat range makes %K undefined rather than infinite -- a series that
    never moved has no position within itself -- so those bars are NaN, not
    50.
    """
    low = df["low"].rolling(k, min_periods=k).min()
    high = df["high"].rolling(k, min_periods=k).max()
    span = (high - low).replace(0, np.nan)
    percent_k = (df["close"] - low) / span * 100.0
    return pd.DataFrame({"k": percent_k, "d": percent_k.rolling(d, min_periods=d).mean()})


def mfi(df: pd.DataFrame, window: int = 14) -> pd.Series:
    """Money Flow Index: RSI weighted by the money changing hands, 0..100.

    Same shape as RSI -- the ratio of up-moves to down-moves over a window --
    but each move is weighted by its bar's typical price times volume rather
    than counted equally. That is the point: it catches the case where price
    keeps climbing on progressively less money, which RSI cannot see.
    """
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    flow = typical * df["volume"]
    rising = typical.diff() > 0
    falling = typical.diff() < 0

    positive = flow.where(rising, 0.0).rolling(window, min_periods=window).sum()
    negative = flow.where(falling, 0.0).rolling(window, min_periods=window).sum()

    ratio = positive / negative.replace(0, np.nan)
    result = 100 - (100 / (1 + ratio))
    # No down-flow at all in the window means every move was up: 100, the
    # same convention `rsi` above uses for a zero average loss.
    return result.where(negative != 0, 100.0).mask((negative == 0) & (positive == 0), 50.0).rename("mfi")


def atr(df: pd.DataFrame, window: int = 14) -> pd.Series:
    """Average True Range (Wilder's smoothing) -- a volatility measure used
    to size Stop-loss/Profit Target distances relative to how much an
    instrument typically moves per bar.

    True range for a bar is the largest of: high-low, |high - prev_close|,
    |low - prev_close|; the first bar (no prev_close) falls back to
    high-low. ATR is the Wilder-smoothed (alpha=1/window) rolling mean of
    true range, matching `rsi`'s smoothing convention in this module.

    Args:
        df: DataFrame with 'high', 'low', 'close' columns.
        window: smoothing period (default 14, the standard ATR length).

    Returns:
        Series aligned to df.index; NaN for the first `window` bars.
    """
    prev_close = df["close"].shift(1)
    true_range = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    true_range.iloc[0] = (df["high"] - df["low"]).iloc[0]

    return true_range.ewm(alpha=1 / window, min_periods=window, adjust=False).mean()


def median_atr(df: pd.DataFrame, mult: float = 1.0) -> float:
    """Whole-chart volatility scale: the median of `atr(df)`, times `mult`.

    A single scalar rather than the per-bar series, because "how far apart
    are two prices, in this instrument's terms" is a whole-chart question --
    and `atr` is NaN for its first `window` bars, so a per-bar lookup would
    fail exactly where the earliest swings sit.

    Falls back to the frame's full high-low range on a series too short for
    ATR to produce anything, and to 1.0 on a frame with no range at all, so
    callers can always divide or multiply by the result.

    Used by `liquidity.find_liquidity_levels` (how close two swings must be
    to count as one pool) and `sr_map.find_sr_levels` (cluster tolerance and
    zone width) -- both need one number describing this instrument's normal
    bar, and both would otherwise hand-roll it.
    """
    scale = atr(df).median()
    if scale != scale or scale <= 0:  # NaN on very short series
        scale = float(df["high"].max() - df["low"].min()) or 1.0
    return float(scale) * mult


def volume_ratio(df: pd.DataFrame, window: int = 20) -> pd.Series:
    """A bar's volume relative to its own trailing rolling average --
    1.0 means average volume, 2.0 means double the recent average, etc.

    Unlike `volume_profile.py`'s Point of Control (a *spatial* average --
    volume per price bin), this is a *time* average -- volume per bar over
    the trailing `window` bars. Used to flag "volume strength" behind a
    setup (e.g. an order block formed on unusually heavy volume).

    Args:
        df: DataFrame with a 'volume' column.
        window: trailing lookback in bars (default 20).

    Returns:
        Series aligned to df.index; NaN for the first `window` bars.
    """
    avg_volume = df["volume"].rolling(window=window, min_periods=window).mean()
    return df["volume"] / avg_volume


def anchored_vwap(df: pd.DataFrame, anchor=None) -> pd.Series:
    """Volume-Weighted Average Price, accumulated from `anchor` onward.

    At each bar, VWAP is the running average of typical price
    `(high + low + close) / 3` weighted by volume, accumulated from the
    anchor bar through that bar -- the same anchored-window idea as
    volume_profile.py's Point of Control, just expressed as a running
    average instead of a histogram.

    Args:
        df: DataFrame with 'high', 'low', 'close', 'volume' columns.
        anchor: a label to start accumulating from (e.g. a swing low, an
            earnings date, a session open) -- passed straight to
            `df.loc[anchor:]`, so it doesn't need to exactly match an index
            entry (any date on/after a gap works for a DatetimeIndex).
            Defaults to `df.index[0]`, i.e. VWAP over the whole window.

    Returns:
        Series aligned to df.index; NaN before the anchor. This is a
        cumulative VWAP, not a daily-session-reset VWAP -- for the
        conventional intraday VWAP that resets each trading day, call this
        once per session (slice `df` to that session's bars first).
    """
    if anchor is None:
        anchor = df.index[0]

    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    windowed_volume = df["volume"].loc[anchor:]
    windowed_pv = typical_price.loc[anchor:] * windowed_volume

    result = pd.Series(np.nan, index=df.index)
    result.loc[anchor:] = windowed_pv.cumsum() / windowed_volume.cumsum()
    return result


def vwap(df: pd.DataFrame) -> pd.Series:
    """VWAP accumulated from the start of `df` -- a convenience call to
    `anchored_vwap` for the common "VWAP over the whole window" case. See
    `anchored_vwap`'s docstring for the daily-session-reset caveat.
    """
    return anchored_vwap(df, anchor=df.index[0])


def anchored_vwap_bands(df: pd.DataFrame, anchor=None, k1: float = 1.0, k2: float = 2.0) -> pd.DataFrame:
    """VWAP plus cumulative volume-weighted standard-deviation bands,
    anchored from `anchor` onward -- same anchoring semantics as
    `anchored_vwap` (delegates to it for the 'vwap' column, so it shares
    that function's daily-session-reset caveat).

    At each bar, the cumulative variance of typical price around VWAP is
    `cumsum(volume * typical_price**2) / cumsum(volume) - vwap**2` (the
    standard "E[X^2] - E[X]^2" identity for a volume-weighted mean),
    clipped at 0 before the square root to absorb float rounding noise on
    a flat/zero-volume window.

    Args:
        df: DataFrame with 'high', 'low', 'close', 'volume' columns.
        anchor: see `anchored_vwap`. Defaults to `df.index[0]`.
        k1/k2: standard-deviation multiples for the inner/outer bands
            (default 1 and 2).

    Returns:
        DataFrame aligned to df.index (NaN before the anchor) with columns
        'vwap', 'std', 'upper_1', 'lower_1', 'upper_2', 'lower_2'. The
        column names are fixed regardless of the actual k1/k2 passed.
    """
    if anchor is None:
        anchor = df.index[0]

    vwap_series = anchored_vwap(df, anchor=anchor)

    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    windowed_volume = df["volume"].loc[anchor:]
    windowed_pv2 = (typical_price.loc[anchor:] ** 2) * windowed_volume

    variance = pd.Series(np.nan, index=df.index)
    variance.loc[anchor:] = windowed_pv2.cumsum() / windowed_volume.cumsum() - vwap_series.loc[anchor:] ** 2
    std = variance.clip(lower=0) ** 0.5

    return pd.DataFrame({
        "vwap": vwap_series,
        "std": std,
        "upper_1": vwap_series + k1 * std,
        "lower_1": vwap_series - k1 * std,
        "upper_2": vwap_series + k2 * std,
        "lower_2": vwap_series - k2 * std,
    })


def daily_returns(series: pd.Series) -> pd.Series:
    """Simple daily percentage returns."""
    return series.pct_change()


def annualized_volatility(returns: pd.Series, periods_per_year: int = 252) -> float:
    """Annualized volatility (std dev of returns scaled by sqrt(periods_per_year))."""
    return float(returns.std(ddof=0) * np.sqrt(periods_per_year))


def max_drawdown(series: pd.Series) -> float:
    """Maximum peak-to-trough decline, expressed as a negative fraction (e.g. -0.23)."""
    running_max = series.cummax()
    drawdown = series / running_max - 1.0
    return float(drawdown.min())


@dataclass(kw_only=True)
class SummaryStats:
    start_date: object | None
    end_date: object | None
    start_price: float
    end_price: float
    total_return_pct: float
    annualized_volatility_pct: float
    max_drawdown_pct: float
    avg_daily_volume: float | None


def summary_stats(df: pd.DataFrame, close_col: str = "close") -> SummaryStats:
    """Compute headline stats for a price series."""
    closes = df[close_col]
    rets = daily_returns(closes)

    return SummaryStats(
        start_date=df.index.min() if df.index.name else None,
        end_date=df.index.max() if df.index.name else None,
        start_price=float(closes.iloc[0]),
        end_price=float(closes.iloc[-1]),
        total_return_pct=float((closes.iloc[-1] / closes.iloc[0] - 1) * 100),
        annualized_volatility_pct=annualized_volatility(rets) * 100,
        max_drawdown_pct=max_drawdown(closes) * 100,
        avg_daily_volume=float(df["volume"].mean()) if "volume" in df else None,
    )


# ---------------------------------------------------------------------------
# Merged from finance/trading_indicators (Phase 4 consolidation) -- the
# duplicate sma/ema/rsi/atr/vwap implementations there were dropped in favor
# of this module's own versions above; only the genuinely new functions
# (session-based VWAP bands, volume delta/CVD) were kept.
# ---------------------------------------------------------------------------


def _vwap_price_source(high: pd.Series, low: pd.Series, close: pd.Series, source: str) -> pd.Series:
    source_norm = source.lower().strip()
    if source_norm in {"typical", "hlc3"}:
        return (high + low + close) / 3.0
    if source_norm in {"close", "c"}:
        return close
    if source_norm in {"hl2"}:
        return (high + low) / 2.0
    raise ValueError("source must be one of: typical, hlc3, close, c, hl2")


# A leading count on a frequency alias ("2D", "7M") that `to_period` accepts
# but does not honour -- see `_period_groups`.
_MULTIPLIED_ALIAS_RE = re.compile(r"^\s*\d+")


def _period_groups(index: pd.Index, period: str | None) -> pd.Series:
    """Group labels for a per-period cumulative reset.

    **Single-unit aliases only.** `DatetimeIndex.to_period` accepts a
    multiplied alias and then ignores the multiplier: over 400 daily bars
    `to_period("7M")` returns 14 groups -- exactly what `"M"` returns, the
    count carried along as a label -- and `to_period("2D")` returns one group
    per bar. Both are silent, so a caller asking for a 7-month anchor would
    get a monthly one and never find out. Anything carrying a count is
    refused here; pass `groups=` to `vwap_bands` instead, built with
    `pd.Grouper`, which does honour it.
    """
    if period is None:
        return pd.Series(0, index=index)
    if not isinstance(index, pd.DatetimeIndex):
        raise ValueError("period/anchor requires a DatetimeIndex")
    if period.lower() in {"session", "day", "d"}:
        return pd.Series(index.normalize(), index=index)
    if _MULTIPLIED_ALIAS_RE.match(period):
        raise ValueError(
            f"period {period!r} carries a multiplier, which to_period accepts but "
            f"silently ignores (it would group as {period.lstrip('0123456789')!r}). "
            f"Build the groups with pd.Grouper and pass them as `groups=` instead."
        )
    return pd.Series(index.to_period(period), index=index)


def vwap_bands(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    std_mult: float = 1.0,
    source: str = "typical",
    reset_period: str | None = "D",
    groups: pd.Series | None = None,
) -> pd.DataFrame:
    """VWAP with +/- standard-deviation bands, volume-weighted and computed
    cumulatively inside each `reset_period` group (distinct from
    `anchored_vwap_bands` above, which anchors from a single fixed point
    rather than resetting every session/period).

    Args:
        groups: pre-built group labels, index-aligned to the inputs. Overrides
            `reset_period` entirely. For anchors `_period_groups` cannot
            express -- a multi-unit period like 7 months, or minute buckets
            aligned to each session's own open rather than to midnight --
            build them with `pd.Grouper` and pass them here. The accumulation
            restarts wherever the label changes, so what the labels *are* does
            not matter, only where they change.
    """
    if std_mult < 0:
        raise ValueError("std_mult must be >= 0")

    price = _vwap_price_source(high=high, low=low, close=close, source=source)
    frame = pd.DataFrame({"price": price, "volume": volume})
    if groups is None:
        groups = _period_groups(frame.index, reset_period)
    elif len(groups) != len(frame):
        raise ValueError("groups must be index-aligned to the price inputs")

    pv = frame["price"] * frame["volume"]
    p2v = (frame["price"] ** 2) * frame["volume"]

    cum_v = frame["volume"].groupby(groups).cumsum().replace(0, np.nan)
    mean = pv.groupby(groups).cumsum() / cum_v
    mean_sq = p2v.groupby(groups).cumsum() / cum_v

    variance = (mean_sq - (mean**2)).clip(lower=0)
    std = variance.pow(0.5)

    out = pd.DataFrame(index=frame.index)
    out["vwap"] = mean
    out["upper"] = mean + std_mult * std
    out["lower"] = mean - std_mult * std
    out["std"] = std
    return out


def bollinger_bands(series: pd.Series, window: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    """Standard Bollinger Bands: an SMA midline +/- `num_std` rolling
    standard deviations. Defaults (20-period, 2 std) match the original
    Bollinger convention and every other charting platform.
    """
    mid = sma(series, window)
    std = series.rolling(window=window, min_periods=window).std()
    out = pd.DataFrame(index=series.index)
    out["mid"] = mid
    out["upper"] = mid + num_std * std
    out["lower"] = mid - num_std * std
    return out


def volume_delta(
    volume: pd.Series | None = None,
    close: pd.Series | None = None,
    open_price: pd.Series | None = None,
    high: pd.Series | None = None,
    low: pd.Series | None = None,
    buy_volume: pd.Series | None = None,
    sell_volume: pd.Series | None = None,
) -> pd.Series:
    """Per-bar volume delta.

    Preferred mode: provide `buy_volume`/`sell_volume` for true order-flow
    delta.

    Approximation modes (no tick data available), in priority order:
      1. `high`/`low` given (with `close`): proportional split via the
         money-flow multiplier `((close-low) - (high-close)) / (high-low)`,
         which ranges over [-1, 1] -- a bar closing near its high skews
         mostly-buy, near its low mostly-sell, and a bar closing at its
         exact midpoint nets to ~zero. Recommended whenever OHLC is
         available: a bar's delta magnitude is only rarely equal to its
         full volume, so the resulting series reads as genuinely distinct
         from Volume rather than a sign-flipped copy of it. A zero-range
         (doji) bar nets to 0, not NaN.
      2. `open_price` given (no `high`/`low`): binary sign from
         close-open -- the *entire* bar's volume is attributed to one
         side, so `abs(volume_delta) == volume` for every bar. Cruder, but
         needs less data.
      3. neither given: binary sign from close.diff() (previous close).
    """
    if buy_volume is not None or sell_volume is not None:
        if buy_volume is None or sell_volume is None:
            raise ValueError("Provide both buy_volume and sell_volume together")
        return (buy_volume - sell_volume).rename("volume_delta")

    if volume is None or close is None:
        raise ValueError("Provide either (buy_volume and sell_volume) or (volume and close)")

    if high is not None and low is not None:
        bar_range = (high - low).replace(0, np.nan)
        multiplier = (((close - low) - (high - close)) / bar_range).fillna(0.0)
        return (volume * multiplier).rename("volume_delta")

    if open_price is not None:
        direction = pd.Series(np.sign((close - open_price).to_numpy()), index=close.index)
    else:
        direction = pd.Series(np.sign(close.diff().to_numpy()), index=close.index).fillna(0)

    return (volume * direction).rename("volume_delta")


def cumulative_volume_delta(delta: pd.Series, anchor: str | None = "D", start_value: float = 0.0) -> pd.Series:
    """Anchored cumulative volume delta -- `anchor="D"` resets each session,
    `anchor=None` runs cumulative across the full series.
    """
    groups = _period_groups(delta.index, anchor)
    return (delta.groupby(groups).cumsum() + start_value).rename("cvd")


def volume_delta_with_cvd(
    volume: pd.Series | None = None,
    close: pd.Series | None = None,
    open_price: pd.Series | None = None,
    high: pd.Series | None = None,
    low: pd.Series | None = None,
    buy_volume: pd.Series | None = None,
    sell_volume: pd.Series | None = None,
    anchor: str | None = "D",
    start_value: float = 0.0,
) -> pd.DataFrame:
    """`volume_delta` and its anchored `cumulative_volume_delta` in one call."""
    delta = volume_delta(
        volume=volume, close=close, open_price=open_price, high=high, low=low,
        buy_volume=buy_volume, sell_volume=sell_volume,
    )
    cvd = cumulative_volume_delta(delta=delta, anchor=anchor, start_value=start_value)
    return pd.concat([delta.rename("volume_delta"), cvd.rename("cvd")], axis=1)


@dataclass(kw_only=True)
class LinearTrendResult:
    fit_dates: list
    fit_values: list
    projection_dates: list
    projection_values: list


def linear_trend_projection(
    df: pd.DataFrame, lookback: int = 100, project_bars: int = 20, close_col: str = "close"
) -> LinearTrendResult:
    """Fit a linear regression line to the last `lookback` bars' close price
    and project it forward `project_bars` bars. Bar-index (not calendar
    days) is used as the x-axis for the fit, so it's robust to uneven bar
    spacing (weekends, session gaps).

    The projected segment's future dates are a stated simplification: daily-
    or-coarser data uses `pd.bdate_range` (skips weekends but not holidays)
    starting the day after the last bar; intraday data just repeats the
    last observed bar interval `project_bars` times. This doesn't account
    for exact holiday calendars or intraday session boundaries -- acceptable
    since it only affects where the projected line's x-values land
    visually, not the correctness of the underlying fitted trend.
    """
    close = df[close_col].dropna()
    window = close.iloc[-lookback:]
    n = len(window)
    x = np.arange(n)
    slope, intercept = np.polyfit(x, window.to_numpy(dtype=float), 1)
    fit_dates = list(window.index)
    fit_values = (slope * x + intercept).tolist()

    last_date = fit_dates[-1]
    index = pd.DatetimeIndex(df.index)
    if len(set(index.time)) <= 1:
        projection_dates = list(pd.bdate_range(start=last_date, periods=project_bars + 1)[1:])
    else:
        step = index[-1] - index[-2] if len(index) >= 2 else pd.Timedelta(0)
        projection_dates = [last_date + step * i for i in range(1, project_bars + 1)]
    projection_values = [float(slope * (n - 1 + i) + intercept) for i in range(1, project_bars + 1)]

    return LinearTrendResult(
        fit_dates=fit_dates,
        fit_values=fit_values,
        projection_dates=projection_dates,
        projection_values=projection_values,
    )

"""Faithful port of BigBeluga's "Session VWAP Profile & Candle Delta" Pine
Script indicator (© BigBeluga, CC BY-NC-SA 4.0 --
https://creativecommons.org/licenses/by-nc-sa/4.0/).

An anchored VWAP with standard-deviation bands, plus -- and this is the part
that is genuinely new here -- a volume profile whose bins span **the bands**
rather than the price range, with each bin carrying a count of how many
bullish and how many bearish candles closed in it. The script calls that pair
the "Candle Delta".

Distinct from the four things it sits closest to:

- `core.session_volume_profile` builds one profile per *calendar day* over
  that day's own high-low range, in matplotlib. Here a "session" is an
  auto-selected higher timeframe -- seven months on daily bars -- and the
  bins are cut between the VWAP bands, so a bar closing outside them
  contributes nothing at all.
- `core.volume_profile.compute_volume_profile` puts each bar's whole volume
  into the single bin holding its typical price, spans the window's own
  high to low, and has no directional counts. Its `ProfileBin` field names
  are mirrored below deliberately -- the renderer duck-types over them --
  but none of its arithmetic is reusable.
- `core.volume_nodes.compute_period_pocs` already produces per-period POCs,
  and those already feed `core.key_levels`. The POCs here are deliberately
  *not* piped into that engine: a second POC family in the same table would
  be a duplicate column rather than a second piece of evidence, which is the
  argument `strategies.setups.intraday.initial_balance_failure` makes about
  setups.
- `core.indicators.volume_delta` is a money-flow *proportion of one bar's
  volume*, a float in [-1, 1]. `bull_count`/`bear_count` here are integer
  counts of candles per price bin. Same word, different unit and different
  axis; neither substitutes for the other.

Covers: the cumulative per-anchor VWAP and its +/- N-sigma bands, the VWAP's
slope for colouring, the auto-timeframe anchor table, manual and ATR-driven
bin counts, the triangular volume smear, per-bin bull/bear candle counts, the
POC, and the failed-probe reversal signals with their cooldown.

Not ported: every colour, width and offset input (presentation the chart
layer owns); the real-time redraw-on-every-bar machinery, which manages
Pine's object limits rather than saying anything about the market; and the
bin bar length
`max(1, round(vol/maxVol * 30))`, which is measured in *chart bars* -- the
renderer here scales bins as a fraction of their own period's width instead,
which behaves better when anchor periods differ in length.

Simplifications from the original script:

- **The profile is computed once per period, from that period's closing
  bands.** The script cuts `binStep` from bands that are still accumulating,
  so on any given bar the whole profile is a function of a band that will
  keep widening. Binning as-you-go and binning against the final bands give
  different answers, and the script does not say which it means. `periods`
  therefore carries `complete`, and the in-progress period's bins and POC
  **repaint** -- `core.periods` states the repo's position on this: a
  reference level taken from an unfinished period is a level that can move
  after you have acted on it.
- Minute anchors bucket from each session's own first bar rather than from
  midnight. `pd.Grouper(origin="start_day")` would cut a 200-minute bucket
  at 10:00 and 13:20 regardless of when the session opened; Pine's `time(htf)`
  aligns to the exchange session. This is closer to the script without
  needing an exchange calendar, and it never straddles an open.
- `maxSessions` **is** honoured, in the renderer rather than here: this
  module computes every period, and `plotly_charts._add_vwap_band_profile`
  draws only the most recent few. That split is deliberate -- the Ask-Claude
  block and any future measurement want every period, while the chart cannot
  afford them. On 15-minute bars the anchor is two days, so 55 days is 158
  periods and ~7,900 rectangles, which is a ten-minute chart request.
- The smear is clamped at the outermost bins: where the script would write
  to `binIndex - 1 == -1`, the weight folds back into the bin itself, so the
  binned volume is conserved exactly rather than leaking off the ends.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import vwap_bands

# Pine `input` defaults live on `compute_vwap_band_profile`'s signature; these
# are the script's hardcoded constants, which it exposes nowhere.
_AUTO_BIN_MIN = 10
_AUTO_BIN_MAX = 250
_AUTO_BIN_ATR_FRAC = 0.5  # calculatedBins = bandSpan / (atr * 0.5)

# Requires at least a count or a unit -- an empty string must not fall
# through to "1 minute".
_PINE_TF_RE = re.compile(r"^(?=.)(\d*)([SDWM]?)$")


# --------------------------------------------------------------- the anchor
def pine_anchor_timeframe(index: pd.DatetimeIndex) -> str:
    """The higher timeframe BigBeluga's auto table picks for this bar spacing.

    Reproduced verbatim from the script's `getAutoHTF()` so the two can be
    diffed line by line, which is why this returns a *Pine* timeframe string
    ("200", "2D", "W", "7M") rather than a pandas alias. The stated intent
    there is "an optimal HTF session duration targeting ~200 candles", and on
    daily bars that lands on seven months -- far longer than "session"
    suggests, and worth knowing before reading a chart drawn with it.
    """
    index = pd.DatetimeIndex(index)
    if len(index) < 2:
        return "D"
    spacing = pd.Series(index).diff().median()

    if spacing < pd.Timedelta(minutes=1):
        seconds = max(1, int(round(spacing.total_seconds())))
        return "15" if seconds <= 5 else "45" if seconds <= 15 else "120"

    if spacing < pd.Timedelta(days=1):
        minutes = max(1, int(round(spacing.total_seconds() / 60)))
        exact = {1: "200", 2: "360", 5: "720", 15: "2D", 30: "4D", 60: "W", 120: "2W"}
        if minutes in exact:
            return exact[minutes]
        # Pine's `=>` default arm, for any multiplier not named above.
        return "D" if minutes < 60 else "M" if minutes < 360 else "3M"

    if spacing < pd.Timedelta(days=7):
        days = max(1, int(round(spacing / pd.Timedelta(days=1))))
        return "7M" if days == 1 else "12M" if days == 2 else "18M"

    if spacing < pd.Timedelta(days=28):
        return "48M"
    return "240M"


def pine_timeframe_to_freq(timeframe: str) -> str:
    """A Pine timeframe string as a pandas offset alias.

    Bare digits are minutes in Pine ("200" is 200 minutes). Raises on anything
    unrecognised rather than falling back: a silent fallback here is exactly
    how an anchor ends up quietly wrong, and being wrong about the anchor
    moves every band, bin and POC on the chart.
    """
    match = _PINE_TF_RE.match((timeframe or "").strip().upper())
    if match is None:
        raise ValueError(f"unrecognised Pine timeframe {timeframe!r}")

    count, unit = match.group(1), match.group(2)
    n = int(count) if count else 1
    if n < 1:
        raise ValueError(f"unrecognised Pine timeframe {timeframe!r}")

    if unit == "":
        return f"{n}min"
    if unit == "S":
        return f"{n}s"
    if unit == "D":
        return f"{n}D"
    if unit == "W":
        return f"{n}W"
    # Pine's "M" in a timeframe string is months. pandas 3 wants the
    # month-*end* alias for a Grouper; "M" alone is no longer accepted.
    return f"{n}ME"


def anchor_groups(index: pd.DatetimeIndex, freq: str) -> pd.Series:
    """Integer anchor-period ids, one per bar.

    Uses `pd.Grouper`, which honours a multiplied alias. `DatetimeIndex
    .to_period` -- what `indicators._period_groups` uses -- does not: it
    accepts "7M" and returns the monthly partition with the 7 carried along
    as a label. That is why `_period_groups` now refuses a multiplied alias
    and points here.

    Minute anchors are bucketed within each calendar day from that day's own
    first bar, so a bucket never straddles a session open.
    """
    index = pd.DatetimeIndex(index)
    if len(index) == 0:
        return pd.Series([], dtype=int, index=index)

    offset = pd.tseries.frequencies.to_offset(freq)
    # A Tick is a fixed duration (minutes, seconds); anything else is a
    # calendar step (days, weeks, months) and `pd.Grouper` aligns it sensibly
    # on its own. Only sub-daily fixed widths need the per-session origin.
    if isinstance(offset, pd.tseries.offsets.Tick) and pd.Timedelta(offset) < pd.Timedelta(days=1):
        return _intraday_groups(index, pd.Timedelta(offset))

    grouped = pd.Series(np.arange(len(index)), index=index)
    return grouped.groupby(pd.Grouper(freq=freq)).ngroup()


def _intraday_groups(index: pd.DatetimeIndex, width: pd.Timedelta) -> pd.Series:
    """Fixed-width buckets measured from each day's own first bar."""
    day = index.normalize()
    frame = pd.DataFrame({"day": day, "ts": index}, index=index)
    first = frame.groupby("day")["ts"].transform("min")
    within = ((frame["ts"] - first) // width).astype("int64")
    # (day, bucket-within-day) -> a dense ascending id.
    keyed = pd.Series(list(zip(day, within)), index=index)
    return keyed.groupby(keyed).ngroup()


# ----------------------------------------------------------------- results
@dataclass(kw_only=True)
class VwapProfileBin:
    low: float           # bin's lower price edge
    high: float          # bin's upper price edge
    volume: float        # smeared volume -- 50% from bars closing here, 25% from each neighbour
    bull_count: int      # candles closing >= open whose close landed in THIS bin (never smeared)
    bear_count: int      # candles closing < open, likewise


@dataclass(kw_only=True)
class VwapAnchorPeriod:
    start: object        # first bar of the anchor period
    end: object          # last bar of it
    # False for the period containing the frame's last bar. Its bands are
    # still accumulating, so its bins, POC and bin_size all still move --
    # nothing here is a level to act on until this is True.
    complete: bool
    vwap: float          # the period's CLOSING values, which is what the bins are cut against
    upper: float
    lower: float
    std: float
    bin_count: int
    bin_size: float      # 0.0 for a degenerate period, which also has no bins
    bins: list[VwapProfileBin] = field(default_factory=list)
    poc_index: int | None = None
    poc_price: float | None = None
    poc_volume: float = 0.0
    # Volume that landed inside the bands, and volume traded in the period at
    # all. They differ by exactly what closed outside the bands, and that gap
    # is the one number saying this profile is band-bounded rather than full.
    binned_volume: float = 0.0
    period_volume: float = 0.0
    bars: int = 0


@dataclass(kw_only=True)
class VwapBandSignal:
    date: object         # the bar that poked out and closed back inside
    price: float         # the band it failed at -- the level, not the bar's close
    direction: str       # "long" | "short" -- the trade the script's triangle implies
    side: str            # "upper" | "lower" -- which band was probed
    bars_since_previous: int | None  # None for the first signal in the frame


@dataclass(kw_only=True)
class VwapBandProfileResult:
    vwap: pd.Series      # bar-by-bar, index-aligned to df
    upper: pd.Series
    lower: pd.Series
    std: pd.Series
    rising: pd.Series    # vwap >= vwap.shift(1) -- Pine's `isVwapRising`, for colouring
    group: pd.Series     # which anchor period each bar belongs to
    anchor_timeframe: str  # the Pine string used ("7M"), auto-selected or supplied
    anchor_freq: str       # the pandas alias it mapped to ("7ME")
    periods: list[VwapAnchorPeriod] = field(default_factory=list)
    signals: list[VwapBandSignal] = field(default_factory=list)


def _empty_result(df: pd.DataFrame, timeframe: str, freq: str) -> VwapBandProfileResult:
    nan = pd.Series(np.nan, index=df.index)
    return VwapBandProfileResult(
        vwap=nan, upper=nan.copy(), lower=nan.copy(), std=nan.copy(),
        rising=pd.Series(False, index=df.index),
        group=pd.Series(0, index=df.index, dtype=int),
        anchor_timeframe=timeframe, anchor_freq=freq,
    )


def compute_vwap_band_profile(
    df: pd.DataFrame,
    *,
    anchor_timeframe: str | None = None,
    band_mult: float = 2.0,
    bin_count: int = 50,
    auto_bin_count: bool = False,
    atr_length: int = 14,
    smear: tuple[float, float, float] = (0.25, 0.50, 0.25),
    signal_cooldown_bars: int = 10,
    min_bars_per_period: int = 10,
) -> VwapBandProfileResult:
    """Anchored VWAP bands, a band-bounded volume profile per anchor period,
    and the failed-probe reversal signals.

    Args:
        anchor_timeframe: Pine's `manualHTF`. `None` uses the auto table
            (Pine's `autoHTF`, on by default there) -- which picks seven
            months on daily bars, so a year of daily data yields two periods.
        band_mult: Pine's `stdevMult`, default 2.0.
        bin_count: Pine's `manualBins`, used unless `auto_bin_count`.
        auto_bin_count: Pine's `autoBins` -- bins = band span / (ATR * 0.5),
            clamped to [10, 250].
        smear: the triangular kernel Pine's `distributeBinVolume` applies,
            as (below, here, above). Clamped at the outermost bins so the
            binned total is conserved.
        signal_cooldown_bars: Pine's `(bar_index - lastSignalBar) >= 10`.
        min_bars_per_period: a period thinner than this gets no profile. The
            script has no such guard, and without one the first period of a
            frame -- often a handful of bars with a near-zero band span --
            produces a profile that is all one bin.
    """
    timeframe = anchor_timeframe or pine_anchor_timeframe(df.index)
    freq = pine_timeframe_to_freq(timeframe)
    if df.empty:
        return _empty_result(df, timeframe, freq)

    groups = anchor_groups(df.index, freq)
    bands = vwap_bands(
        df["high"], df["low"], df["close"], df["volume"],
        std_mult=band_mult,
        # Pine accumulates `close * volume`, not the hlc3 this repo defaults to.
        source="close",
        groups=groups,
    )
    atr_series = compute_atr(df, window=atr_length)

    result = VwapBandProfileResult(
        vwap=bands["vwap"], upper=bands["upper"], lower=bands["lower"], std=bands["std"],
        rising=bands["vwap"] >= bands["vwap"].shift(1),
        group=groups, anchor_timeframe=timeframe, anchor_freq=freq,
    )

    last_group = groups.iloc[-1]
    for gid, positions in groups.groupby(groups).groups.items():
        window = df.loc[positions]
        result.periods.append(_build_period(
            window, bands.loc[positions], atr_series.loc[positions],
            complete=bool(gid != last_group),
            bin_count=bin_count, auto_bin_count=auto_bin_count,
            smear=smear, min_bars_per_period=min_bars_per_period,
        ))

    result.signals = _find_signals(df, bands, cooldown_bars=signal_cooldown_bars)
    return result


def _resolve_bin_count(
    span: float, last_atr: float, *, bin_count: int, auto_bin_count: bool
) -> int:
    """Pine's `calcBins`, with a fallback the script does not have.

    ATR is NaN for the first `atr_length` bars and can be 0.0 on a flat
    stretch; the script would divide by it regardless. Falling back to the
    manual count keeps a period that cannot be graded from being graded at
    one bin, which would put all its volume at a single fabricated POC.
    """
    if not auto_bin_count:
        return bin_count
    if not np.isfinite(last_atr) or last_atr <= 0 or span <= 0:
        return bin_count
    calculated = round(span / (last_atr * _AUTO_BIN_ATR_FRAC))
    return int(min(_AUTO_BIN_MAX, max(_AUTO_BIN_MIN, calculated)))


def _build_period(
    window: pd.DataFrame,
    window_bands: pd.DataFrame,
    window_atr: pd.Series,
    *,
    complete: bool,
    bin_count: int,
    auto_bin_count: bool,
    smear: tuple[float, float, float],
    min_bars_per_period: int,
) -> VwapAnchorPeriod:
    # The period's CLOSING bands -- see the docstring on `complete`.
    upper = float(window_bands["upper"].iloc[-1])
    lower = float(window_bands["lower"].iloc[-1])
    period_volume = float(window["volume"].sum())

    period = VwapAnchorPeriod(
        start=window.index[0], end=window.index[-1], complete=complete,
        vwap=float(window_bands["vwap"].iloc[-1]),
        upper=upper, lower=lower, std=float(window_bands["std"].iloc[-1]),
        bin_count=0, bin_size=0.0,
        period_volume=period_volume, bars=len(window),
    )

    span = upper - lower
    # A degenerate period yields an empty profile rather than raising: one bar
    # per anchor makes the variance identically zero, and a frame's first
    # period is usually a partial one.
    if not np.isfinite(span) or span <= 0 or len(window) < min_bars_per_period:
        return period

    n_bins = _resolve_bin_count(
        span, float(window_atr.iloc[-1]), bin_count=bin_count, auto_bin_count=auto_bin_count
    )
    bin_size = span / n_bins
    period.bin_count = n_bins
    period.bin_size = bin_size

    volume = np.zeros(n_bins, dtype=float)
    bull = np.zeros(n_bins, dtype=int)
    bear = np.zeros(n_bins, dtype=int)

    closes = window["close"].to_numpy(dtype=float)
    opens = window["open"].to_numpy(dtype=float)
    volumes = window["volume"].to_numpy(dtype=float)
    below_w, here_w, above_w = smear

    # Bar by bar, in the script's own statement order.
    for i in range(len(closes)):
        price = closes[i]
        # Band-bounded: a bar closing outside contributes nothing at all,
        # which is what makes `binned_volume` differ from `period_volume`.
        if not (lower <= price <= upper):
            continue
        k = int(min(n_bins - 1, max(0, np.floor((price - lower) / bin_size))))
        v = volumes[i]

        volume[k] += v * here_w
        # Pine writes to k-1/k+1 only when in range, which leaks the weight
        # off the ends. Folding it back conserves the binned total instead.
        if k - 1 >= 0:
            volume[k - 1] += v * below_w
        else:
            volume[k] += v * below_w
        if k + 1 < n_bins:
            volume[k + 1] += v * above_w
        else:
            volume[k] += v * above_w

        # Counts are NOT smeared -- a candle closed in one bin, and saying it
        # half-closed in the neighbours would make the pair meaningless.
        if closes[i] >= opens[i]:
            bull[k] += 1
        else:
            bear[k] += 1

    period.bins = [
        VwapProfileBin(
            low=lower + b * bin_size, high=lower + (b + 1) * bin_size,
            volume=float(volume[b]), bull_count=int(bull[b]), bear_count=int(bear[b]),
        )
        for b in range(n_bins)
    ]
    period.binned_volume = float(volume.sum())

    if period.binned_volume > 0:
        # First-wins on ties, matching `volume_profile.compute_volume_profile`.
        poc = int(np.argmax(volume))
        period.poc_index = poc
        period.poc_price = lower + (poc + 0.5) * bin_size
        period.poc_volume = float(volume[poc])
    return period


def _find_signals(
    df: pd.DataFrame, bands: pd.DataFrame, *, cooldown_bars: int
) -> list[VwapBandSignal]:
    """Pine's `upperSignal`/`lowerSignal`: a bar that pokes through a band and
    closes back inside it.

    Run against the **bar-by-bar** bands rather than the period's closing
    ones. Unlike the profile, this is a live trigger -- the band it failed at
    is the band that existed when it failed, and grading it against a value
    only known at the period's end would be hindsight.
    """
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    upper = bands["upper"].to_numpy(dtype=float)
    lower = bands["lower"].to_numpy(dtype=float)

    signals: list[VwapBandSignal] = []
    last_i: int | None = None  # matches Pine's `var int lastSignalBar = -9999`

    for i in range(len(df)):
        if not np.isfinite(upper[i]) or not np.isfinite(lower[i]):
            continue
        if last_i is not None and (i - last_i) < cooldown_bars:
            continue

        if highs[i] > upper[i] and closes[i] < upper[i]:
            side, price, direction = "upper", upper[i], "short"
        elif lows[i] < lower[i] and closes[i] > lower[i]:
            side, price, direction = "lower", lower[i], "long"
        else:
            continue

        signals.append(VwapBandSignal(
            date=df.index[i], price=float(price), direction=direction, side=side,
            bars_since_previous=None if last_i is None else i - last_i,
        ))
        last_i = i
    return signals

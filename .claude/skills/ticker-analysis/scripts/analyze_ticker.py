"""Multi-timeframe read on one ticker: trend, price movement, what the
indicators are saying, and the tradeable setups -- each setup's hit rate
measured by backtesting it on this ticker's own history.

Every number printed here is computed from `market_lab`'s own library. No
figure is estimated, and every hit rate carries the sample size it came
from, because a 2-of-3 win rate is not 67% in any useful sense.

Usage:
    uv run python .claude/skills/ticker-analysis/scripts/analyze_ticker.py BHP.AX
    uv run python .claude/skills/ticker-analysis/scripts/analyze_ticker.py AAPL --json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from dataclasses import asdict, dataclass, field

import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.indicators import ema, rsi
from market_lab.core.liquidity import find_liquidity_levels
from market_lab.core.patterns.candlestick_patterns import CandlestickPatternDetector
from market_lab.core.structure import analyze_structure, current_bias
from market_lab.core.trend_matrix import compute_trend_matrix
from market_lab.core.trendlines import find_swing_trendlines
from market_lab.core.volume_profile import compute_volume_profile
from market_lab.core.waves import find_wave_counts
from market_lab.data.router import get_ohlcv, market_of
from market_lab.horizons import resolve as resolve_horizon
from market_lab.probabilities.measure import (
    MIN_MEANINGFUL_SAMPLE,
    PENDING_WINDOW_BARS,
    measure_setup,
    pending_levels,
)
from market_lab.strategies.registry import SETUP_REGISTRY

# Each finer rung gets a shorter window, matching yfinance's own intraday
# retention (60m keeps ~730 days, anything finer ~60). Fixed by design so
# runs stay comparable -- the same ladder reasoning as the
# multi-timeframe-volume-profile skill.
LADDER: list[tuple[str, int]] = [
    ("daily", 380),
    ("4h", 120),
    ("1h", 45),
    ("15min", 12),
]



# A timeframe whose last bar lags the freshest rung by more than this is
# called out. The feeds behind these rungs differ by market -- OpenD serves
# US symbols under its own subscription limits while `.AX` goes to yfinance
# -- so a ladder can silently mix a current intraday frame with a months-old
# daily one. Reading a trend off that is worse than reading nothing.
STALE_AFTER_DAYS = 5


@dataclass
class LiveLevel:
    """A level this setup produced recently that price has not yet reached."""
    setup: str
    direction: str
    entry: float
    stop: float | None
    target: float | None
    detected: str
    distance_pct: float          # how far price must travel to trigger it


@dataclass
class SetupStats:
    setup: str
    historical_levels: int      # how many this setup produced over the window
    entered: int                # of those, how many actually filled
    no_entry: int               # detected but price never came back
    win_rate: float | None      # wins / entered
    avg_r: float | None         # average R-multiple per entered trade
    total_r: float
    note: str = ""


@dataclass
class TimeframeRead:
    ktype: str
    lookback_days: int
    bars: int
    last_bar: str
    last_close: float
    trend_bias: str
    trend_matrix: str
    ema_stack: str
    rsi14: float | None
    atr14: float | None
    atr_pct: float | None
    swings: int
    structure_events: str
    range_position: float | None
    resting_liquidity: dict[str, int] = field(default_factory=dict)
    nearest_liquidity: dict[str, float] = field(default_factory=dict)
    trendlines: dict[str, float] = field(default_factory=dict)
    wave: str | None = None
    patterns_recent: list[str] = field(default_factory=list)
    volume_profile: dict[str, float] = field(default_factory=dict)
    error: str | None = None


def _fetch(symbol: str, ktype: str, lookback_days: int) -> pd.DataFrame:
    df = get_ohlcv(symbol, ktype=ktype, lookback_days=lookback_days)
    if df is None or df.empty:
        raise ValueError(f"no data for {symbol} at {ktype}")
    df.columns = [str(c).lower() for c in df.columns]
    return df


def _ema_stack(df: pd.DataFrame) -> str:
    """Where price sits against the 10/30/60 EMAs -- the fastest read on
    whether the timeframe is trending or churning."""
    close = df["close"]
    if len(close) < 60:
        return "insufficient history"
    e10, e30, e60 = ema(close, 10).iloc[-1], ema(close, 30).iloc[-1], ema(close, 60).iloc[-1]
    price = close.iloc[-1]
    if price > e10 > e30 > e60:
        return "bullish (price > 10 > 30 > 60)"
    if price < e10 < e30 < e60:
        return "bearish (price < 10 < 30 < 60)"
    return "mixed (EMAs not stacked)"


def _read_timeframe(symbol: str, ktype: str, lookback_days: int) -> TimeframeRead:
    try:
        df = _fetch(symbol, ktype, lookback_days)
    except Exception as exc:
        return TimeframeRead(
            ktype=ktype, lookback_days=lookback_days, bars=0, last_bar="",
            last_close=float("nan"),
            trend_bias="?", trend_matrix="?", ema_stack="?", rsi14=None, atr14=None,
            atr_pct=None, swings=0, structure_events="", range_position=None,
            error=str(exc),
        )

    close = df["close"]
    last = float(close.iloc[-1])
    swings, events = analyze_structure(df, lookback=3)

    read = TimeframeRead(
        ktype=ktype,
        lookback_days=lookback_days,
        bars=len(df),
        last_bar=str(df.index[-1])[:16],
        last_close=last,
        trend_bias=current_bias(events) or "neutral",
        trend_matrix="?",
        ema_stack=_ema_stack(df),
        rsi14=float(rsi(close).iloc[-1]) if len(close) > 14 else None,
        atr14=None,
        atr_pct=None,
        swings=len(swings),
        structure_events=", ".join(f"{e.label}({e.direction[:4]})" for e in events[-3:]),
        range_position=None,
    )

    bar_atr = compute_atr(df)
    if bar_atr.notna().any():
        read.atr14 = float(bar_atr.iloc[-1])
        read.atr_pct = round(100.0 * read.atr14 / last, 2)

    # Where in its own range the timeframe is currently sitting -- 0 at the
    # window low, 1 at the high. Cheap but tells you a lot about whether a
    # long is chasing.
    lo, hi = float(df["low"].min()), float(df["high"].max())
    if hi > lo:
        read.range_position = round((last - lo) / (hi - lo), 2)

    try:
        tm = compute_trend_matrix(df)
        read.trend_matrix = tm.flips[-1].direction if tm.flips else "no flip yet"
    except Exception as exc:
        read.trend_matrix = f"failed: {exc}"

    try:
        levels = find_liquidity_levels(df, swings)
        resting = [lv for lv in levels if not lv.swept]
        read.resting_liquidity = {
            "buyside": sum(1 for lv in resting if lv.side == "buyside"),
            "sellside": sum(1 for lv in resting if lv.side == "sellside"),
        }
        # The nearest untaken pool either side is where price is most likely
        # to be drawn next.
        above = [lv.price for lv in resting if lv.side == "buyside" and lv.price > last]
        below = [lv.price for lv in resting if lv.side == "sellside" and lv.price < last]
        if above:
            read.nearest_liquidity["buyside"] = round(min(above), 4)
        if below:
            read.nearest_liquidity["sellside"] = round(max(below), 4)
    except Exception:
        pass

    try:
        for line in find_swing_trendlines(df):
            read.trendlines[line.kind] = round(line.end_price, 4)
    except Exception:
        pass

    try:
        counts = find_wave_counts(swings)
        if counts:
            c = counts[0]
            read.wave = f"{c.direction} {c.kind} (fit {c.score:.2f})"
            if c.extended_wave:
                read.wave += f", W{c.extended_wave} extended"
    except Exception:
        pass

    try:
        detector = CandlestickPatternDetector(df.rename(columns=str.capitalize))
        hits = detector.detect_all_patterns()
        recent_cutoff = df.index[max(0, len(df) - 5)]
        read.patterns_recent = sorted(
            {h.pattern_name for h in hits if h.date >= recent_cutoff and h.signal_type != "neutral"}
        )
    except Exception:
        pass

    try:
        profile = compute_volume_profile(df)
        if profile is not None:
            read.volume_profile = {
                "poc": round(float(profile.poc), 4),
                "vah": round(float(profile.vah), 4),
                "val": round(float(profile.val), 4),
            }
    except Exception:
        pass

    return read


def _setup_stats(df: pd.DataFrame) -> tuple[list[SetupStats], list[LiveLevel]]:
    """Each registered setup backtested on this ticker's own history, plus
    the levels that are still live right now.

    Delegates to `market_lab.probabilities.measure`, which is where this
    logic now lives -- the watchlist sweep and the `setup-backtest` skill
    call the same functions, so the same question asked three ways gives one
    answer instead of three implementations drifting apart. The dataclasses
    here stay as they are: they are this report's presentation shape, a
    subset of what `SetupMeasurement` carries.

    The hit rate is what this setup did on *this* symbol over the loaded
    window -- not a general claim about the setup, and not a prediction.
    `entered` is the honest denominator: levels that never filled are
    excluded from the rate but reported separately, since a setup that
    rarely triggers is a different problem from one that triggers and loses.
    """
    horizon = resolve_horizon("swing", market_of(df.attrs.get("symbol", "")) if df.attrs else "US")
    bar_atr = compute_atr(df)

    stats: list[SetupStats] = []
    live: list[LiveLevel] = []

    for setup_id, definition in SETUP_REGISTRY.items():
        # The session-anchored intraday setups cannot fire on this daily frame,
        # and listing a screenful of "no levels in this window" against them
        # reads as evidence they failed rather than as a frame they were never
        # measured on. This ladder is anchored on daily, so it reports the
        # setups that declare the swing horizon.
        if "swing" not in definition.horizons:
            continue

        measurement, trades, _ = measure_setup(df, bar_atr, setup_id, definition.detect_fn, horizon)

        stats.append(
            SetupStats(
                setup=setup_id,
                historical_levels=measurement.levels,
                entered=measurement.entered,
                no_entry=measurement.no_entry,
                win_rate=round(measurement.win_rate, 3) if measurement.win_rate is not None else None,
                avg_r=round(measurement.avg_r, 2) if measurement.avg_r is not None else None,
                total_r=round(measurement.total_r, 2),
                note=measurement.note,
            )
        )

        for level in pending_levels(df, bar_atr, trades, horizon, window_bars=PENDING_WINDOW_BARS):
            live.append(
                LiveLevel(
                    setup=level.setup,
                    direction=level.direction,
                    entry=level.entry,
                    stop=level.stop,
                    target=level.target,
                    detected=level.detected[:10],
                    distance_pct=level.distance_pct,
                )
            )

    # Closest to trigger first -- those are the ones worth watching.
    live.sort(key=lambda lv: abs(lv.distance_pct))
    return stats, live


def _stale_frames(reads: list[TimeframeRead]) -> tuple[list[str], str]:
    """Timeframes whose last bar lags the freshest rung, and that rung's date.

    Cross-market feeds can serve one rung current and another months behind
    (OpenD's US history against yfinance's, for instance). Comparing every
    rung against the freshest available -- rather than against today -- keeps
    this honest over a weekend or a market holiday, when *every* frame is
    legitimately a few days old.
    """
    dated = []
    for r in reads:
        if not r.last_bar:
            continue
        try:
            dated.append((r.ktype, pd.Timestamp(r.last_bar).tz_localize(None)))
        except Exception:
            continue  # an unparseable stamp must not cost us the whole report
    if not dated:
        return [], ""
    freshest = max(ts for _, ts in dated)
    stale = [f"{k} ({(freshest - ts).days}d behind)"
             for k, ts in dated if (freshest - ts).days > STALE_AFTER_DAYS]
    return stale, str(freshest)[:16]


def _fmt_pct(value: float | None) -> str:
    return "--" if value is None else f"{value * 100:.0f}%"


def _print_report(symbol: str, reads: list[TimeframeRead], setups: list[SetupStats],
                  live: list[LiveLevel]) -> None:
    print(f"\n{'=' * 78}\n  {symbol} — multi-timeframe read\n{'=' * 78}")

    print(f"\n{'TF':<7}{'bars':>6}{'last bar':>18}{'close':>11}{'trend':>9}{'matrix':>9}"
          f"{'RSI':>6}{'ATR%':>6}{'range':>7}  EMAs")
    print("-" * 96)
    for r in reads:
        if r.error:
            print(f"{r.ktype:<7}{'--':>6}  {r.error}")
            continue
        print(f"{r.ktype:<7}{r.bars:>6}{r.last_bar:>18}{r.last_close:>11.4f}"
              f"{r.trend_bias:>9}{r.trend_matrix:>9}{(r.rsi14 or 0):>6.1f}"
              f"{(r.atr_pct or 0):>6.2f}"
              f"{(r.range_position if r.range_position is not None else 0):>7.2f}  {r.ema_stack}")

    stale, freshest = _stale_frames(reads)
    if stale:
        print(f"\n  !! STALE DATA -- freshest bar anywhere on this ladder is {freshest}.")
        print(f"     Behind it: {', '.join(stale)}.")
        print("     These rungs are served by different feeds. Any read below that")
        print("     crosses a stale rung -- and the setup backtest, which runs on")
        print("     daily -- describes the past, not the present.")

    for r in reads:
        if r.error:
            continue
        print(f"\n-- {r.ktype} " + "-" * (74 - len(r.ktype)))
        if r.structure_events:
            print(f"   structure     : {r.structure_events}  ({r.swings} swings)")
        if r.resting_liquidity:
            near = ", ".join(f"{k} @ {v}" for k, v in r.nearest_liquidity.items())
            print(f"   liquidity     : {r.resting_liquidity.get('buyside', 0)} buyside / "
                  f"{r.resting_liquidity.get('sellside', 0)} sellside resting"
                  + (f"; nearest {near}" if near else ""))
        if r.trendlines:
            print(f"   trendlines    : " + ", ".join(f"{k} @ {v}" for k, v in r.trendlines.items()))
        if r.volume_profile:
            vp = r.volume_profile
            print(f"   volume profile: POC {vp['poc']}  VA {vp['val']}-{vp['vah']}")
        if r.wave:
            print(f"   wave count    : {r.wave}")
        if r.patterns_recent:
            print(f"   patterns (5b) : {', '.join(r.patterns_recent)}")

    print(f"\n{'=' * 78}\n  Setups — hit rates backtested on {symbol}'s own history (daily)\n{'=' * 78}")
    print(f"{'setup':<28}{'levels':>8}{'filled':>8}{'unfilled':>10}{'win':>7}{'avg R':>8}{'tot R':>8}")
    print("-" * 78)
    for s in setups:
        print(f"{s.setup:<28}{s.historical_levels:>8}{s.entered:>8}{s.no_entry:>10}"
              f"{_fmt_pct(s.win_rate):>7}{(s.avg_r if s.avg_r is not None else 0):>8.2f}"
              f"{s.total_r:>8.2f}")
        if s.note:
            print(f"{'':<28}  ^ {s.note}")

    print("\nHit rates are what each setup did on THIS ticker over the window above --")
    print("historical, not predictive, and not a claim about the setup in general.")
    print(f"Anything under {MIN_MEANINGFUL_SAMPLE} filled trades is flagged and should be read as an anecdote.")

    print(f"\n{'=' * 78}\n  Live levels — detected in the last {PENDING_WINDOW_BARS} bars, not yet triggered"
          f"\n{'=' * 78}")
    if not live:
        print("  none — no recent level is still waiting for price.\n")
        return
    print(f"{'setup':<28}{'dir':>6}{'entry':>10}{'stop':>10}{'target':>10}{'away':>8}  detected")
    print("-" * 78)
    for lv in live:
        stop = f"{lv.stop:.4f}" if lv.stop is not None else "--"
        target = f"{lv.target:.4f}" if lv.target is not None else "--"
        print(f"{lv.setup:<28}{lv.direction:>6}{lv.entry:>10.4f}{stop:>10}{target:>10}"
              f"{lv.distance_pct:>7.2f}%  {lv.detected}")
    print("\nStops and targets are the backtester's own defaults (1x ATR each, ~1:1 planned)")
    print("-- the same rules the hit rates above were measured under. Change the rule and")
    print("those rates no longer apply.\n")


def _print_sentiment(sentiment: dict | None) -> None:
    """The tone line, in its own section.

    Kept out of `_print_report` rather than appended to it: that function
    returns early when there are no live levels, and context that only appears
    on some runs is worse than none.
    """
    if not sentiment:
        return

    print(f"{'=' * 78}\n  Context — not part of any number above\n{'=' * 78}")
    print(f"  sentiment  {sentiment['label']}: bullish {sentiment['bull_pct']:.0f}% / "
          f"bearish {sentiment['bear_pct']:.0f}% / neutral {sentiment['neutral_pct']:.0f}% "
          f"({sentiment['post_count']} community posts, {sentiment['news_count']} articles)")
    for headline in sentiment.get("top_headlines", [])[:3]:
        print(f"    - {headline[:88]}")
    print("  Fetched now; the hit rates above were measured over months of bars. Different")
    print("  kinds of evidence -- read it as background, not as confirmation.\n")


def _sentiment(symbol: str) -> dict | None:
    """News and community tone, if the sentiment layer is reachable.

    Context only, printed in its own section: it describes the last few hours
    of chatter while every hit rate above was measured over months of bars.
    Those are not the same kind of evidence, so this enters none of them. Any
    failure degrades to None -- a news endpoint must never break an analysis.
    """
    try:
        from dataclasses import asdict as _asdict

        from market_lab.data.sentiment import sentiment_snapshot
    except ImportError:
        return None

    try:
        snapshot = sentiment_snapshot(symbol)
    except Exception as exc:
        print(f"sentiment unavailable: {exc}", file=sys.stderr)
        return None

    return _asdict(snapshot) if snapshot.available else None


@contextlib.contextmanager
def _quiet_stdout():
    """Send everything written to stdout to stderr instead, at the file
    descriptor level.

    The data router's broker client installs a logging handler bound to the
    real `sys.stdout` when it is imported, so `contextlib.redirect_stdout`
    -- which only rebinds the Python-level name -- does not reach it. Moving
    fd 1 itself catches that handler and any C-level write besides, which is
    what keeps `--json` pipeable and the plain report free of connection
    chatter.
    """
    sys.stdout.flush()
    saved = os.dup(1)
    try:
        os.dup2(2, 1)
        yield
    finally:
        sys.stdout.flush()
        os.dup2(saved, 1)
        os.close(saved)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON instead")
    parser.add_argument("--setup-lookback", type=int, default=380,
                        help="daily bars used for the setup backtest (default 380)")
    parser.add_argument("--no-sentiment", action="store_true",
                        help="skip the news/community tone line (context only; never affects a number)")
    args = parser.parse_args(argv)

    symbol = args.ticker.strip().upper()

    with _quiet_stdout():
        reads = [_read_timeframe(symbol, ktype, days) for ktype, days in LADDER]
        try:
            setups, live = _setup_stats(_fetch(symbol, "daily", args.setup_lookback))
        except Exception as exc:
            print(f"setup backtest unavailable: {exc}", file=sys.stderr)
            setups, live = [], []
        sentiment = None if args.no_sentiment else _sentiment(symbol)

    if args.json:
        print(json.dumps(
            {"ticker": symbol,
             "timeframes": [asdict(r) for r in reads],
             "setups": [asdict(s) for s in setups],
             "live_levels": [asdict(lv) for lv in live],
             "sentiment": sentiment},
            indent=2, default=str,
        ))
    else:
        _print_report(symbol, reads, setups, live)
        _print_sentiment(sentiment)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

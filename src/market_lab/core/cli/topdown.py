"""ICT-style multi-timeframe top-down bias check, e.g. Daily -> H4 -> H1 -> M15.

For each selected timeframe, fetches recent candles and uses structure.py's
BOS/ChoCH detection to read the prevailing bias, plus pd_array.py's dealing
range to see whether price is currently in premium or discount. Then walks
the standard ICT top-down cascade top to bottom:

    - The highest (first) timeframe sets the overall bias.
    - Each lower timeframe either agrees with the one above it (aligned —
      keep trading that direction) or disagrees (a pullback — only trade it
      as far as the higher timeframe's premium/discount zone, then resume
      with the higher timeframe's trend).
    - The lowest (last) timeframe is the entry timeframe: once the bottom
      two agree and price is on the correct side of the top timeframe's
      zone, that's the highest-probability window.

This mirrors https://innercircletrader.net/tutorials/ict-top-down-analysis/.
Bias here is inferred by reusing the same swing/BOS/ChoCH machinery as
analyze.py (structure.py), not a separate implementation.

Structure candle downshift: each display timeframe's swings/BOS/ChoCH are
read off a *finer* candle than the display timeframe itself -- 3 rungs down
a standard interval ladder (Daily -> M30, H4 -> M15, H1 -> M5, M15 -> M1, and
so on; see structure_ktype_for()) -- for a cleaner swing read, while the
fetch window is scaled to cover roughly the same calendar span. The display
timeframe still sets the conceptual bias/zone; only its resolution changes.

Usage:
    python topdown.py US.AAPL
    python topdown.py US.AAPL --timeframes week,day,4h,1h
    python topdown.py US.AAPL --timeframes 1d,1h --bars 200
    python topdown.py US.AAPL --chart-type candle
    python topdown.py US.AAPL -o outputs/aapl_topdown.png
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field

import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from market_lab.core import pd_array, structure
from market_lab.core.cli.base import BaseCommand, ChartTypeArgMixin
from market_lab.data.moomoo_client import MoomooClient
from market_lab.core.ktypes import MINUTES_PER_BAR, resolve_ktype

# Standard interval ladder, finest -> coarsest. Used both to auto-pick
# default bars/lookback depth (Daily-or-coarser vs. intraday) and to derive
# each display timeframe's structure-detection candle (structure_ktype_for).
LADDER = ["K_1M", "K_5M", "K_15M", "K_30M", "K_60M", "K_240M", "K_DAY", "K_WEEK", "K_MON", "K_QUARTER", "K_YEAR"]

# How many rungs finer than its own display candle each timeframe's structure
# (swings/BOS/ChoCH) is read on. 3 rungs reproduces the ICT convention this
# was modeled on exactly: Daily->M30, H4->M15, H1->M5, M15->M1 (clamped there,
# M1 has nowhere finer to go).
STRUCTURE_DOWNSHIFT_RUNGS = 3

# Display name for every native Moomoo KLType name ktypes.py can resolve to.
NICE_NAME = {
    "K_1M": "M1", "K_3M": "M3", "K_5M": "M5", "K_10M": "M10", "K_15M": "M15",
    "K_30M": "M30", "K_60M": "H1", "K_120M": "H2", "K_180M": "H3", "K_240M": "H4",
    "K_DAY": "Daily", "K_WEEK": "Weekly", "K_MON": "Monthly",
    "K_QUARTER": "Quarterly", "K_YEAR": "Yearly",
}

DEFAULT_TIMEFRAMES = "day,4h,1h,15min"  # the original Daily -> H4 -> H1 -> M15 cascade

# Generous cap on the *structure* candle's bar count, so a deep display-bar
# count downshifted to a much finer candle (e.g. 300 Daily bars -> M30) can't
# balloon into an enormous request. Matches periods.MAX_COUNT_FOR_PERIOD.
MAX_STRUCTURE_BARS = 5000


@dataclass(kw_only=True)
class TimeframeResult:
    ktype: str
    structure_ktype: str
    df: pd.DataFrame
    swings: list = field(default_factory=list)
    events: list = field(default_factory=list)
    bias: str | None = None
    zone: str | None = None
    dealing_range: pd_array.DealingRange | None = None
    last_close: float | None = None
    last_date: object | None = None
    capped: bool = False


def structure_ktype_for(display_ktype: str) -> str:
    """The candle interval actually used for swing/BOS/ChoCH detection on a
    given display timeframe -- STRUCTURE_DOWNSHIFT_RUNGS rungs finer on the
    standard ladder (clamped at the finest, K_1M): Daily -> M30, H4 -> M15,
    H1 -> M5, M15 -> M1, Weekly -> H1, Monthly -> H4, and so on.

    Timeframes outside the standard ladder (K_3M, K_10M, K_120M, K_180M) have
    no defined downshift and use their own candles for structure.
    """
    if display_ktype not in LADDER:
        return display_ktype
    idx = max(LADDER.index(display_ktype) - STRUCTURE_DOWNSHIFT_RUNGS, 0)
    return LADDER[idx]


def _default_bars_lookback(display_ktype: str) -> tuple[int, int]:
    """Default (bars, swing_lookback) for a display timeframe, before any
    structure-ktype downshift/scaling is applied. Daily-or-coarser gets a
    deeper window for a stable bias; everything sub-daily (including the
    non-ladder extras, K_3M/K_10M/K_120M/K_180M) gets a shorter, more recent
    one -- same split the original fixed Daily/H4/H1/M15 cascade used.
    """
    if display_ktype in LADDER and LADDER.index(display_ktype) >= LADDER.index("K_DAY"):
        return 300, 4
    return 150, 3


def build_timeframes(
    spec: str, bars_override: int | None = None, swing_lookback_override: int | None = None
) -> list[tuple[str, str, int, int]]:
    """Parse a `--timeframes` spec into (display_name, display_ktype, bars,
    swing_lookback) tuples, top to bottom.

    `spec` is a comma-separated list of friendly interval names or native
    K_* names (same aliases as ktypes.resolve_ktype), e.g. "day,4h,1h,15min"
    or "week,day,4h". `bars_override`/`swing_lookback_override`, if given,
    replace the auto-picked default for every timeframe in the list.

    Raises:
        ValueError: if `spec` is empty or names an unknown interval.
    """
    items = [v.strip() for v in spec.split(",") if v.strip()]
    if not items:
        raise ValueError("--timeframes must name at least one timeframe.")

    timeframes = []
    for item in items:
        ktype = resolve_ktype(item)
        name = NICE_NAME.get(ktype, ktype)
        default_bars, default_lookback = _default_bars_lookback(ktype)
        bars = bars_override if bars_override is not None else default_bars
        lookback = swing_lookback_override if swing_lookback_override is not None else default_lookback
        timeframes.append((name, ktype, bars, lookback))
    return timeframes


def bias_word(bias: str | None) -> str:
    return {"up": "BULLISH", "down": "BEARISH", None: "UNCLEAR"}[bias]


def analyze_timeframe(client: MoomooClient, code: str, display_ktype: str, bars: int, swing_lookback: int) -> TimeframeResult:
    """Fetch one timeframe's structure candles and compute bias + premium/discount zone.

    `bars`/`swing_lookback` are expressed in terms of `display_ktype` (e.g.
    "150 H1 bars, lookback 3" meaning a ~150-hour window with a 3-hour pivot
    window), but structure is actually read off structure_ktype_for(display_ktype)
    -- a finer candle -- scaled to cover roughly the same calendar window, for
    a cleaner swing/BOS/ChoCH read. See structure_ktype_for's docstring.
    """
    structure_ktype = structure_ktype_for(display_ktype)
    ratio = 1.0
    if structure_ktype != display_ktype:
        ratio = MINUTES_PER_BAR[display_ktype] / MINUTES_PER_BAR[structure_ktype]

    uncapped_bars = round(bars * ratio)
    fetch_bars = min(uncapped_bars, MAX_STRUCTURE_BARS)
    fetch_lookback = max(round(swing_lookback * ratio), 1)

    df = client.get_historical_klines(code, ktype=structure_ktype, max_count=fetch_bars)

    result = TimeframeResult(
        ktype=display_ktype, structure_ktype=structure_ktype, df=df,
        capped=uncapped_bars > MAX_STRUCTURE_BARS,
    )
    if df.empty:
        return result

    result.last_close = float(df["close"].iloc[-1])
    result.last_date = df.index[-1]

    if len(df) < 2 * fetch_lookback + 3:
        return result  # not enough bars for a swing to even form

    swings, events = structure.analyze_structure(df, lookback=fetch_lookback)
    dealing_range = pd_array.compute_dealing_range(swings)

    result.swings = swings
    result.events = events
    result.bias = structure.current_bias(events)
    result.dealing_range = dealing_range
    if dealing_range:
        result.zone = pd_array.classify_zone(result.last_close, dealing_range)

    return result


def relation(higher_bias: str | None, lower_bias: str | None) -> str:
    if higher_bias is None or lower_bias is None:
        return "unclear"
    return "aligned" if higher_bias == lower_bias else "pullback"


def build_report(results: dict[str, TimeframeResult], code: str, names: list[str]) -> str:
    lines = ["=" * 64, f"ICT TOP-DOWN ANALYSIS — {code}", "=" * 64]

    for name in names:
        r = results[name]
        if r.last_close is None:
            lines.append(f"\n{name}: no data returned.")
            continue
        if r.bias is None and r.dealing_range is None:
            lines.append(f"\n{name} ({r.ktype}): insufficient bars for a clean read.")
            continue

        zone_str = r.zone.upper() if r.zone else "n/a"
        lines.append(
            f"\n{name} ({r.ktype}, structure on {r.structure_ktype}): bias={bias_word(r.bias)}, "
            f"price in {zone_str}, last close {r.last_close:.2f} @ {r.last_date}"
        )
        if r.dealing_range:
            dr = r.dealing_range
            lines.append(f"      dealing range: {dr.low:.2f} - {dr.high:.2f}  (EQ {dr.equilibrium:.2f})")
        if r.events:
            e = r.events[-1]
            lines.append(f"      last structure break: {e.date.date()} {e.label} ({e.direction})")
        if r.capped:
            lines.append(
                f"      note: bar count capped at {MAX_STRUCTURE_BARS} {r.structure_ktype} bars "
                "-- window is narrower than the full span --bars implied."
            )

    if len(names) >= 2:
        lines.append("\n" + "-" * 64)
        lines.append("CASCADE (each row vs. the timeframe above it)")
        lines.append("-" * 64)

        for higher, lower in zip(names, names[1:]):
            h, l = results[higher], results[lower]
            rel = relation(h.bias, l.bias)
            if rel == "aligned":
                lines.append(f"\n{lower} agrees with {higher} ({bias_word(l.bias)}) -> trade with the trend.")
            elif rel == "pullback":
                target_zone = "discount" if h.bias == "up" else "premium"
                lines.append(
                    f"\n{lower} ({bias_word(l.bias)}) is pulling back against {higher} ({bias_word(h.bias)}) "
                    f"-> treat as temporary; target is the {higher} {target_zone} zone, then resume with {higher}'s trend."
                )
            else:
                lines.append(f"\n{lower} vs {higher}: unclear (insufficient data on one side).")

    lines.append("\n" + "-" * 64)
    lines.append("RECOMMENDATION")
    lines.append("-" * 64)
    lines.append("\n" + recommendation(results, names))

    return "\n".join(lines)


def recommendation(results: dict[str, TimeframeResult], names: list[str]) -> str:
    top = results[names[0]]
    overall_bias = top.bias

    if overall_bias is None:
        return f"{names[0]} bias is unclear (not enough structure breaks yet) — wait for a cleaner read before trading."

    direction = "BUY" if overall_bias == "up" else "SELL"
    bad_zone = "premium" if overall_bias == "up" else "discount"
    good_zone = "discount" if overall_bias == "up" else "premium"

    if top.zone == bad_zone:
        return (
            f"{names[0]} bias is {bias_word(overall_bias)} but price is sitting in {bad_zone.upper()} "
            f"— that's a poor price to {direction.lower()} from. Wait for a retracement into {good_zone} "
            f"before looking for {direction} setups."
        )

    if len(names) < 2:
        return (
            f"{names[0]} bias is {bias_word(overall_bias)} and price is in {top.zone or 'n/a'} "
            f"— a reasonable place to look for {direction} setups. Only one timeframe was selected, "
            "so there's no lower-timeframe confirmation to check."
        )

    bottom_aligned = relation(results[names[-2]].bias, results[names[-1]].bias) == "aligned"
    top_pair_relation = relation(results[names[0]].bias, results[names[1]].bias)

    if bottom_aligned and top_pair_relation != "pullback":
        return (
            f"{', '.join(names)} broadly support {direction}, and price is on the right side "
            f"({top.zone or 'n/a'}) of the {names[0]} range. Look for a {names[-1]} confirmation "
            f"(MSS or FVG) to trigger the {direction.lower()}, targeting the next {names[1]}/{names[0]} "
            "premium or discount extreme."
        )

    return (
        f"{names[0]} bias is {bias_word(overall_bias)} and price is in {top.zone or 'n/a'}, but the lower "
        f"timeframes aren't fully aligned yet. Wait for {names[-2]} and {names[-1]} to agree with the "
        f"{direction} bias before entering."
    )


def plot_topdown_chart(results: dict[str, TimeframeResult], names: list[str], code: str, output_path: str, chart_type: str = "line") -> None:
    """chart_type: 'line' (close price) or 'candle' (OHLC candlesticks via
    mplfinance, rendered onto each row's own Axes -- see the mplfinance
    "external axes" pattern). pd_array.plot_pd_zone_on_axis works unchanged
    either way: it only draws horizontal (Y-based) zones/labels, never
    touching X, so it doesn't care whether the row's X-axis is real dates
    (line) or mplfinance's row-indexed positions (candle).
    """
    fig, axes = plt.subplots(len(names), 1, figsize=(11, 3 * len(names) + 1))
    if len(names) == 1:
        axes = [axes]  # plt.subplots returns a bare Axes (not an array) for n=1

    for ax, name in zip(axes, names):
        r = results[name]
        df = r.df
        if df.empty:
            ax.set_title(f"{name}: no data returned", fontsize=10, loc="left")
            ax.axis("off")
            continue

        if chart_type == "candle":
            ohlc = df.rename(
                columns={"open": "Open", "high": "High", "low": "Low", "close": "Close"}
            )[["Open", "High", "Low", "Close"]]
            # warn_too_much_data: rows here routinely carry hundreds-to-thousands
            # of bars by design (see MAX_STRUCTURE_BARS); mplfinance's default
            # "too much data" warning threshold is far below that.
            mpf.plot(ohlc, type="candle", style="yahoo", ax=ax, warn_too_much_data=MAX_STRUCTURE_BARS + 1)
        else:
            ax.plot(df.index, df["close"], color="black", linewidth=1)

        if r.dealing_range:
            pd_array.plot_pd_zone_on_axis(ax, r.dealing_range, label_x=0.995)

        bias_str = bias_word(r.bias)
        zone_str = f", zone: {r.zone.upper()}" if r.zone else ""
        ax.set_title(
            f"{name} ({r.ktype}, structure: {r.structure_ktype}) — bias: {bias_str}{zone_str}",
            fontsize=10, loc="left",
        )
        ax.grid(alpha=0.3)
        ax.tick_params(labelsize=8)

    fig.suptitle(f"{code} — ICT Top-Down Analysis ({' -> '.join(names)})", fontsize=13)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


class TopdownCommand(BaseCommand, ChartTypeArgMixin):
    __doc__ = __doc__
    default_output_filename = "topdown.png"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--timeframes",
            default=DEFAULT_TIMEFRAMES,
            help="Comma-separated timeframes, highest to lowest -- top to bottom of the "
            "cascade. Friendly names (day, 4h, 1h, 15min, week, ...) or native K_* names, "
            f"same aliases as --ktype elsewhere. Default: {DEFAULT_TIMEFRAMES}.",
        )
        parser.add_argument(
            "--bars",
            type=int,
            default=None,
            help="Override the auto-picked bar count for every selected timeframe "
            "(normally 300 for Daily-or-coarser, 150 for intraday).",
        )
        parser.add_argument(
            "--swing-lookback",
            type=int,
            default=None,
            help="Override the auto-picked swing-pivot lookback for every selected "
            "timeframe (normally 4 for Daily-or-coarser, 3 for intraday).",
        )
        self.add_chart_type_argument(
            parser,
            help="Chart style for every row: 'line' (close price) or 'candle' (OHLC "
            "candlesticks via mplfinance). Default line.",
        )

    def execute(self, args: argparse.Namespace, output_path: str) -> bool:
        try:
            timeframes = build_timeframes(args.timeframes, args.bars, args.swing_lookback)
        except ValueError as e:
            print(e)
            return False

        names = [name for name, *_ in timeframes]
        if len(names) < 2:
            print("Note: only one timeframe selected -- no cascade to reason about, just a single-timeframe bias/zone read.\n")

        results: dict[str, TimeframeResult] = {}
        with MoomooClient() as client:
            for name, ktype, bars, lookback in timeframes:
                results[name] = analyze_timeframe(client, args.code, ktype, bars, lookback)

        print(build_report(results, args.code, names))

        plot_topdown_chart(results, names, args.code, output_path, chart_type=args.chart_type)
        return True


def main() -> None:
    TopdownCommand().main()


if __name__ == "__main__":
    main()

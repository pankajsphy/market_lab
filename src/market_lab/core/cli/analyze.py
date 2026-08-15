"""Fetch historical data for a stock and run a small technical analysis.

Computes SMA(20/50), EMA(20/50), MACD(12/26/9), and RSI(14); prints a summary;
and saves a chart as a PNG next to this script — either a line chart or a
candlestick chart — with volume plus whichever indicators you choose,
market-structure annotations (swing highs/lows, BOS, ChoCH), and the full
ICT PD Array toolkit (premium/discount zone, Fair Value Gaps, Order Blocks,
Breaker Blocks, Mitigation Blocks, the Unicorn model, and NDOG/NWOG).

Usage:
    python analyze.py US.AAPL
    python analyze.py US.AAPL --period 6mo
    python analyze.py US.AAPL --period 1y --chart-type candle
    python analyze.py US.AAPL --days 365 --ktype K_DAY
    python analyze.py US.AAPL --period 5d --ktype 15min --chart-type candle
    python analyze.py US.AAPL --period 1mo --ktype 4h --indicators vwap
    python analyze.py HK.00700 --period ytd -o hk_tencent.png
    python analyze.py US.AAPL --period 1y --swing-lookback 5
    python analyze.py US.AAPL --no-structure
    python analyze.py US.AAPL --indicators ema20,ema50,macd
    python analyze.py US.AAPL --period 1y --chart-type candle --indicators sma20,ema50,rsi,macd
    python analyze.py US.AAPL --period 6mo --indicators avwap --anchor 2026-06-01
    python analyze.py US.AAPL --period 1y --indicators pdzone,fvg,ob,breaker
    python analyze.py US.AAPL --period 1y --indicators pdarray   # every PD Array tool at once
"""

from __future__ import annotations

import argparse

import matplotlib.lines as mlines
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
import mplfinance as mpf

from market_lab.core import pd_array
from market_lab.core.cli.base import BaseCommand, ChartTypeArgMixin, KtypeArgMixin
from market_lab.data.moomoo_client import MoomooClient
from market_lab.core.indicators import anchored_vwap, ema, macd, rsi, sma, summary_stats, vwap
from market_lab.core.periods import MAX_COUNT_FOR_PERIOD, PERIOD_CHOICES, resolve_period
from market_lab.core.structure import StructureEvent, SwingPoint, analyze_structure, plot_structure_on_axis

# Overlay indicators are drawn directly on the price panel. Order here is
# also the draw order (independent of the order the user types them in).
OVERLAY_SPECS = {
    "sma20": {"column": "sma20", "label": "SMA 20", "color": "tab:blue"},
    "sma50": {"column": "sma50", "label": "SMA 50", "color": "tab:orange"},
    "ema20": {"column": "ema20", "label": "EMA 20", "color": "tab:green"},
    "ema50": {"column": "ema50", "label": "EMA 50", "color": "tab:red"},
    "vwap": {"column": "vwap", "label": "VWAP", "color": "tab:brown"},
    "avwap": {"column": "avwap", "label": "Anchored VWAP", "color": "tab:purple"},
}
# Panel indicators get their own sub-panel below price/volume, in this order.
PANEL_ORDER = ["rsi", "macd"]
# PD Array overlays: drawn on the price panel, but not simple line series —
# shaded zones/boxes handled by pd_array.py. "pdarray" (below) is a shortcut
# that expands to all of these.
PD_ARRAY_INDICATORS = ["pdzone", "fvg", "ob", "breaker", "mitigation", "unicorn", "ndog", "nwog"]
# Kinds that need events/swings from structure.py (mitigation & unicorn need
# order blocks/breakers too, chained in compute_pd_array_artifacts).
PD_ARRAY_NEEDS_STRUCTURE = {"pdzone", "ob", "breaker", "mitigation", "unicorn"}

ALL_INDICATOR_CHOICES = list(OVERLAY_SPECS) + PANEL_ORDER + PD_ARRAY_INDICATORS
DEFAULT_INDICATORS = "sma20,sma50,rsi"


def indicator_list(value: str) -> list[str]:
    """argparse type= callback: parse/validate a comma-separated indicator list.

    "pdarray" is a shortcut for every PD_ARRAY_INDICATORS entry at once.
    """
    items = [v.strip().lower() for v in value.split(",") if v.strip()]

    if "pdarray" in items:
        items = [i for i in items if i != "pdarray"]
        for extra in PD_ARRAY_INDICATORS:
            if extra not in items:
                items.append(extra)

    invalid = [v for v in items if v not in ALL_INDICATOR_CHOICES]
    if invalid:
        raise argparse.ArgumentTypeError(
            f"Unknown indicator(s): {', '.join(invalid)}. "
            f"Choose from: {', '.join(ALL_INDICATOR_CHOICES)}, or 'pdarray' for all PD Array tools."
        )
    return items


def fetch_data(client: MoomooClient, args: argparse.Namespace):
    """Fetch historical klines according to --period or --days."""
    if args.period:
        start, end = resolve_period(args.period)
        return client.get_historical_klines(
            args.code, ktype=args.ktype, start=start, end=end, max_count=MAX_COUNT_FOR_PERIOD
        )

    days = args.days if args.days is not None else 180
    return client.get_historical_klines(args.code, ktype=args.ktype, max_count=days)


def compute_indicators(df) -> None:
    """Add every available indicator column to df (cheap; we just plot a subset).

    'avwap' is the exception -- it needs an --anchor date, so main() adds it
    separately once args are known (see the avwap handling there).
    """
    df["sma20"] = sma(df["close"], 20)
    df["sma50"] = sma(df["close"], 50)
    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["rsi14"] = rsi(df["close"], 14)
    df["vwap"] = vwap(df)

    macd_df = macd(df["close"])
    df["macd"] = macd_df["macd"]
    df["macd_signal"] = macd_df["signal"]
    df["macd_hist"] = macd_df["histogram"]


def compute_pd_array_artifacts(args: argparse.Namespace, df, swings: list[SwingPoint], events: list[StructureEvent]) -> dict:
    """Compute whichever PD Array structures were requested via --indicators.

    Centralized so print_pd_array_summary / plot_line_chart / plot_candle_chart
    all share the same computation instead of redoing it independently.
    """
    art: dict = {}

    if "pdzone" in args.indicators:
        art["dealing_range"] = pd_array.compute_dealing_range(swings)

    if "fvg" in args.indicators or "unicorn" in args.indicators:
        art["fvgs"] = pd_array.find_fair_value_gaps(df)

    if any(k in args.indicators for k in ("ob", "breaker", "unicorn")):
        art["order_blocks"] = pd_array.find_order_blocks(df, events)

    if any(k in args.indicators for k in ("breaker", "unicorn")):
        art["breakers"] = pd_array.find_breaker_blocks(art.get("order_blocks", []), df)

    if "mitigation" in args.indicators:
        art["mitigation_blocks"] = pd_array.find_mitigation_blocks(df, events)

    if "unicorn" in args.indicators:
        art["unicorns"] = pd_array.find_unicorn_setups(art.get("breakers", []), art.get("fvgs", []))

    daily_only = args.ktype == "K_DAY"
    if "ndog" in args.indicators:
        art["ndog"] = pd_array.find_ndog(df) if daily_only else []
        art["ndog_skipped"] = not daily_only
    if "nwog" in args.indicators:
        art["nwog"] = pd_array.find_nwog(df) if daily_only else []
        art["nwog_skipped"] = not daily_only

    return art


def print_summary(args: argparse.Namespace, df) -> None:
    stats = summary_stats(df)
    span_label = args.period or f"last {len(df)} bars"

    print(f"\n=== {args.code} ({args.ktype}, {span_label}, {len(df)} bars) ===")
    print(f"Indicators:         {', '.join(args.indicators) or '(none)'}")
    print(f"Range:              {df.index.min().date()} -> {df.index.max().date()}")
    print(f"Start / End price:  {stats.start_price:.2f} -> {stats.end_price:.2f}")
    print(f"Total return:       {stats.total_return_pct:+.2f}%")
    print(f"Annualized vol:     {stats.annualized_volatility_pct:.2f}%")
    print(f"Max drawdown:       {stats.max_drawdown_pct:.2f}%")
    if stats.avg_daily_volume:
        print(f"Avg volume:         {stats.avg_daily_volume:,.0f}")

    if "rsi" in args.indicators:
        latest_rsi = df["rsi14"].dropna()
        if not latest_rsi.empty:
            rsi_val = latest_rsi.iloc[-1]
            signal = "overbought" if rsi_val > 70 else "oversold" if rsi_val < 30 else "neutral"
            print(f"Latest RSI(14):     {rsi_val:.1f} ({signal})")

    if "macd" in args.indicators:
        last_macd = df["macd"].iloc[-1]
        last_signal = df["macd_signal"].iloc[-1]
        cross = "bullish (MACD > signal)" if last_macd > last_signal else "bearish (MACD < signal)"
        print(f"Latest MACD/Signal: {last_macd:.2f} / {last_signal:.2f} ({cross})")


def print_pd_array_summary(args: argparse.Namespace, df, pd_artifacts: dict) -> None:
    if "pdzone" in args.indicators:
        dr = pd_artifacts.get("dealing_range")
        if dr:
            zone = pd_array.classify_zone(float(df["close"].iloc[-1]), dr)
            print(
                f"\nPD Zone: price is in {zone.upper()} "
                f"(range {dr.low:.2f}-{dr.high:.2f}, EQ {dr.equilibrium:.2f})"
            )
        else:
            print("\nPD Zone: not enough swings yet to compute a dealing range.")

    def _count_line(label: str, zones: list) -> None:
        open_count = sum(1 for z in zones if not z.filled)
        print(f"\n{label}: {len(zones)} found ({open_count} still open/unmitigated)")

    if "fvg" in args.indicators:
        _count_line("Fair Value Gaps", pd_artifacts.get("fvgs", []))

    if "ob" in args.indicators:
        _count_line("Order Blocks", pd_artifacts.get("order_blocks", []))

    if "breaker" in args.indicators:
        _count_line("Breaker Blocks", pd_artifacts.get("breakers", []))

    if "mitigation" in args.indicators:
        _count_line("Mitigation Blocks", pd_artifacts.get("mitigation_blocks", []))

    if "unicorn" in args.indicators:
        print(f"\nUnicorn setups (Breaker + FVG confluence): {len(pd_artifacts.get('unicorns', []))} found")

    if "ndog" in args.indicators:
        if pd_artifacts.get("ndog_skipped"):
            print("\nNDOG: skipped — only computed on Daily bars (use --ktype K_DAY).")
        else:
            _count_line("NDOG (New Day Opening Gaps)", pd_artifacts.get("ndog", []))

    if "nwog" in args.indicators:
        if pd_artifacts.get("nwog_skipped"):
            print("\nNWOG: skipped — only computed on Daily bars (use --ktype K_DAY).")
        else:
            _count_line("NWOG (New Week Opening Gaps)", pd_artifacts.get("nwog", []))


def print_structure_summary(swings: list[SwingPoint], events: list[StructureEvent]) -> None:
    if not swings:
        print("\nMarket structure: not enough bars for the chosen --swing-lookback.")
        return

    print(f"\nMarket structure: {len(swings)} swing points, {len(events)} BOS/ChoCH events")
    if events:
        print("Recent structure breaks:")
        for e in events[-5:]:
            print(
                f"  {e.date.date()}  {e.label:<5} {e.direction:<8} "
                f"(broke {e.level_date.date()} level @ {e.price:.2f})"
            )


def _chart_title(args: argparse.Namespace, chart_kind: str) -> str:
    overlay_labels = [OVERLAY_SPECS[o]["label"] for o in OVERLAY_SPECS if o in args.indicators]
    parts = [chart_kind]
    if overlay_labels:
        parts.append(" + ".join(overlay_labels))
    parts.append("volume")
    if "rsi" in args.indicators:
        parts.append("RSI(14)")
    if "macd" in args.indicators:
        parts.append("MACD(12,26,9)")

    pd_labels = {
        "pdzone": "PD zone", "fvg": "FVG", "ob": "OB", "breaker": "Breaker",
        "mitigation": "MB", "unicorn": "Unicorn", "ndog": "NDOG", "nwog": "NWOG",
    }
    parts.extend(label for key, label in pd_labels.items() if key in args.indicators)

    return f"{args.code} — " + ", ".join(parts)


def _pd_array_legend_handles(args: argparse.Namespace) -> list:
    """Proxy legend entries for whichever PD Array overlays are selected."""
    handles = []
    if "pdzone" in args.indicators:
        handles.append(mpatches.Patch(color="red", alpha=0.15, label="Premium zone"))
        handles.append(mpatches.Patch(color="green", alpha=0.15, label="Discount zone"))
    if "fvg" in args.indicators:
        handles.append(mpatches.Patch(color="tab:green", alpha=0.25, label="Bullish FVG"))
        handles.append(mpatches.Patch(color="tab:red", alpha=0.25, label="Bearish FVG"))

    for kind in ("ob", "breaker", "mitigation", "unicorn", "ndog", "nwog"):
        if kind in args.indicators:
            style = pd_array.ZONE_STYLES[kind]
            handles.append(
                mlines.Line2D([], [], color=style["bullish"], linestyle=style["linestyle"], label=style["label"])
            )
    return handles


def _draw_pd_array_zones(ax, args: argparse.Namespace, pd_artifacts: dict, x_for) -> None:
    """Draw whichever PD Array zone-box overlays were selected (everything
    except pdzone/fvg, which have their own dedicated plot functions)."""
    zone_sources = {
        "ob": "order_blocks", "breaker": "breakers", "mitigation": "mitigation_blocks",
        "unicorn": "unicorns", "ndog": "ndog", "nwog": "nwog",
    }
    for kind, key in zone_sources.items():
        if kind in args.indicators:
            zones = pd_artifacts.get(key, [])
            if zones:
                pd_array.plot_zones_on_axis(ax, zones, x_for=x_for, kind=kind)


def plot_line_chart(args: argparse.Namespace, df, swings, events, pd_artifacts: dict, output_path: str) -> None:
    """Line chart: close + selected overlays on top, volume, then any selected panels."""
    panels = [p for p in PANEL_ORDER if p in args.indicators]
    n_rows = 2 + len(panels)
    height_ratios = [3, 1] + [1] * len(panels)

    fig, axes = plt.subplots(
        n_rows, 1, figsize=(11, 6 + 2 * len(panels)), sharex=True, gridspec_kw={"height_ratios": height_ratios}
    )
    ax_price, ax_vol = axes[0], axes[1]
    extra_axes = dict(zip(panels, axes[2:])) if panels else {}

    if pd_artifacts.get("dealing_range"):
        pd_array.plot_pd_zone_on_axis(ax_price, pd_artifacts["dealing_range"])

    if "fvg" in args.indicators:
        pd_array.plot_fvgs_on_axis(ax_price, pd_artifacts.get("fvgs", []), x_for=lambda d: d)

    _draw_pd_array_zones(ax_price, args, pd_artifacts, x_for=lambda d: d)

    ax_price.plot(df.index, df["close"], label="Close", color="black", linewidth=1.2)
    for key, spec in OVERLAY_SPECS.items():
        if key in args.indicators:
            ax_price.plot(df.index, df[spec["column"]], label=spec["label"], color=spec["color"], linewidth=1)
    ax_price.set_title(_chart_title(args, "price"))
    ax_price.set_ylabel("Price")
    ax_price.grid(alpha=0.3)

    structure_handles = []
    if args.structure and swings:
        y_span = float(df["high"].max() - df["low"].min())
        structure_handles = plot_structure_on_axis(ax_price, swings, events, x_for=lambda d: d, y_span=y_span)

    pd_handles = _pd_array_legend_handles(args)
    price_handles, price_labels = ax_price.get_legend_handles_labels()
    extra_handles = structure_handles + pd_handles
    ax_price.legend(
        handles=price_handles + extra_handles,
        labels=price_labels + [h.get_label() for h in extra_handles],
        loc="upper left",
        fontsize=8,
    )

    if "volume" in df:
        ax_vol.bar(df.index, df["volume"], color="tab:gray", width=1.0)
    ax_vol.set_ylabel("Volume")
    ax_vol.grid(alpha=0.3)

    if "rsi" in extra_axes:
        ax_rsi = extra_axes["rsi"]
        ax_rsi.plot(df.index, df["rsi14"], color="tab:purple", linewidth=1)
        ax_rsi.axhline(70, color="red", linestyle="--", linewidth=0.8)
        ax_rsi.axhline(30, color="green", linestyle="--", linewidth=0.8)
        ax_rsi.set_ylabel("RSI(14)")
        ax_rsi.set_ylim(0, 100)
        ax_rsi.grid(alpha=0.3)

    if "macd" in extra_axes:
        ax_macd = extra_axes["macd"]
        hist_colors = ["#26a69a" if v >= 0 else "#ef5350" for v in df["macd_hist"]]
        ax_macd.bar(df.index, df["macd_hist"], color=hist_colors, width=1.0, alpha=0.6, label="Histogram")
        ax_macd.plot(df.index, df["macd"], color="tab:blue", linewidth=1, label="MACD")
        ax_macd.plot(df.index, df["macd_signal"], color="tab:orange", linewidth=1, label="Signal")
        ax_macd.axhline(0, color="gray", linewidth=0.8)
        ax_macd.set_ylabel("MACD")
        ax_macd.legend(loc="upper left", fontsize=7)
        ax_macd.grid(alpha=0.3)

    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def plot_candle_chart(args: argparse.Namespace, df, swings, events, pd_artifacts: dict, output_path: str) -> None:
    """Candlestick chart via mplfinance: OHLC + selected overlays, volume, selected panels."""
    ohlc = df.rename(
        columns={"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
    )[["Open", "High", "Low", "Close", "Volume"]]

    addplots = []
    for key, spec in OVERLAY_SPECS.items():
        if key in args.indicators:
            addplots.append(mpf.make_addplot(df[spec["column"]], color=spec["color"], width=1.0))

    panels = [p for p in PANEL_ORDER if p in args.indicators]
    panel_idx = {name: 2 + i for i, name in enumerate(panels)}

    if "rsi" in panel_idx:
        pidx = panel_idx["rsi"]
        rsi_upper = df["rsi14"].copy()
        rsi_upper[:] = 70
        rsi_lower = df["rsi14"].copy()
        rsi_lower[:] = 30
        addplots += [
            mpf.make_addplot(df["rsi14"], panel=pidx, color="tab:purple", ylabel="RSI(14)", width=1.0),
            mpf.make_addplot(rsi_upper, panel=pidx, color="red", linestyle="--", width=0.8),
            mpf.make_addplot(rsi_lower, panel=pidx, color="green", linestyle="--", width=0.8),
        ]

    if "macd" in panel_idx:
        pidx = panel_idx["macd"]
        hist_colors = ["#26a69a" if v >= 0 else "#ef5350" for v in df["macd_hist"]]
        addplots += [
            mpf.make_addplot(df["macd_hist"], panel=pidx, type="bar", color=hist_colors, ylabel="MACD", width=0.7, alpha=0.6),
            mpf.make_addplot(df["macd"], panel=pidx, color="tab:blue", width=1.0),
            mpf.make_addplot(df["macd_signal"], panel=pidx, color="tab:orange", width=1.0),
        ]

    panel_ratios = (3, 1) + (1,) * len(panels)

    fig, axlist = mpf.plot(
        ohlc,
        type="candle",
        style="yahoo",
        addplot=addplots if addplots else None,
        volume=True,
        panel_ratios=panel_ratios,
        figsize=(11, 6 + 2 * len(panels)),
        title=f"\n{_chart_title(args, 'candlestick')}",
        returnfig=True,
    )
    ax_price = axlist[0]

    # mplfinance's primary/secondary y-axis pair for each panel isn't always
    # synced when using returnfig=True (a known quirk) — the secondary can be
    # left with a stale/bogus range. Force it to match the primary for every
    # extra panel, and additionally pin RSI to the real 0-100 scale.
    for name, pidx in panel_idx.items():
        primary, secondary = axlist[2 * pidx], axlist[2 * pidx + 1]
        if name == "rsi":
            primary.set_ylim(0, 100)
        secondary.set_ylim(primary.get_ylim())

    # mplfinance's default candle axis is row-indexed (0..n-1), not real dates.
    pos_of = {date: i for i, date in enumerate(df.index)}

    if pd_artifacts.get("dealing_range"):
        pd_array.plot_pd_zone_on_axis(ax_price, pd_artifacts["dealing_range"])

    if "fvg" in args.indicators:
        pd_array.plot_fvgs_on_axis(ax_price, pd_artifacts.get("fvgs", []), x_for=lambda d: pos_of[d])

    _draw_pd_array_zones(ax_price, args, pd_artifacts, x_for=lambda d: pos_of[d])

    overlay_handles = [
        mlines.Line2D([], [], color=spec["color"], label=spec["label"])
        for key, spec in OVERLAY_SPECS.items()
        if key in args.indicators
    ]

    structure_handles = []
    if args.structure and swings:
        y_span = float(df["high"].max() - df["low"].min())
        structure_handles = plot_structure_on_axis(
            ax_price, swings, events, x_for=lambda d: pos_of[d], y_span=y_span
        )

    pd_handles = _pd_array_legend_handles(args)
    all_handles = overlay_handles + structure_handles + pd_handles
    if all_handles:
        ax_price.legend(handles=all_handles, loc="upper left", fontsize=8)

    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)


class AnalyzeCommand(BaseCommand, KtypeArgMixin, ChartTypeArgMixin):
    __doc__ = __doc__
    default_output_filename = "analysis.png"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        span_group = parser.add_mutually_exclusive_group()
        span_group.add_argument(
            "--period",
            choices=PERIOD_CHOICES,
            default=None,
            help=(
                "Lookback window: " + ", ".join(PERIOD_CHOICES) + ". "
                "Takes priority over --days if both are given."
            ),
        )
        span_group.add_argument(
            "--days",
            type=int,
            default=None,
            help="Number of most-recent bars to fetch (default 180 if --period is not used).",
        )

        self.add_ktype_argument(
            parser,
            help="Candle interval: friendly (5min, 15min, 1h, 4h, day, week, month, ...) "
            "or native Moomoo names (K_5M, K_240M, ...). Default K_DAY (daily). "
            "NDOG/NWOG only compute on K_DAY.",
        )
        self.add_chart_type_argument(
            parser,
            help="Chart style: 'line' (close price + overlays) or 'candle' (OHLC candlesticks). Default line.",
        )

        parser.add_argument(
            "--indicators",
            type=indicator_list,
            default=indicator_list(DEFAULT_INDICATORS),
            help=(
                "Comma-separated list of indicators to display. Overlays (drawn on "
                f"price): {', '.join(OVERLAY_SPECS)}. Panels (own sub-chart): "
                f"{', '.join(PANEL_ORDER)}. PD Array (drawn on price): "
                f"{', '.join(PD_ARRAY_INDICATORS)}, or 'pdarray' for all of them at once. "
                "Default: " + DEFAULT_INDICATORS + "."
            ),
        )
        parser.add_argument(
            "--anchor",
            default=None,
            help="Anchor date 'YYYY-MM-DD' for the 'avwap' overlay (required if 'avwap' is in --indicators; ignored otherwise).",
        )
        parser.add_argument(
            "--swing-lookback",
            type=int,
            default=3,
            help="Bars required on each side of a swing high/low pivot (default 3). "
            "Larger values find fewer, more significant swings.",
        )
        parser.add_argument(
            "--no-structure",
            dest="structure",
            action="store_false",
            help="Disable swing/BOS/ChoCH annotations (they're on by default).",
        )

    def execute(self, args: argparse.Namespace, output_path: str) -> bool:
        with MoomooClient() as client:
            df = fetch_data(client, args)

        if df.empty:
            print(f"No data returned for {args.code}. Check the code, period, and market coverage.")
            return False

        compute_indicators(df)

        if "avwap" in args.indicators:
            if args.anchor:
                df["avwap"] = anchored_vwap(df, anchor=args.anchor)
            else:
                print("\nAnchored VWAP ('avwap') skipped: pass --anchor YYYY-MM-DD to use it.")
                args.indicators = [i for i in args.indicators if i != "avwap"]

        print_summary(args, df)

        # Swings/events are computed whenever needed for either the structure
        # annotations or any structure-dependent PD Array tool, even if
        # --no-structure was passed (that flag only controls whether
        # swing/BOS/ChoCH are *drawn*).
        needs_structure_data = args.structure or any(k in args.indicators for k in PD_ARRAY_NEEDS_STRUCTURE)
        swings, events = analyze_structure(df, lookback=args.swing_lookback) if needs_structure_data else ([], [])

        if args.structure:
            print_structure_summary(swings, events)

        pd_artifacts = compute_pd_array_artifacts(args, df, swings, events)
        print_pd_array_summary(args, df, pd_artifacts)

        if args.chart_type == "candle":
            plot_candle_chart(args, df, swings, events, pd_artifacts, output_path)
        else:
            plot_line_chart(args, df, swings, events, pd_artifacts, output_path)

        return True


def main() -> None:
    AnalyzeCommand().main()


if __name__ == "__main__":
    main()

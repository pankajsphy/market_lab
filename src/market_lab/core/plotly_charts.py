"""Interactive Plotly version of analyze.py's static candlestick chart.

Same building blocks as the matplotlib/mplfinance charts elsewhere in this
package (indicator overlays, volume, RSI, market structure, PD zone, Fair
Value Gaps) -- just rendered as a single zoomable/pannable Plotly figure with
hover tooltips instead of a saved PNG.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .indicators import LinearTrendResult
from .liquidity import LiquidityLevel
from .patterns.candlestick_patterns import PatternResult
from .pd_array import ZONE_STYLES, DealingRange, FairValueGap, PDArrayZone
from .sr_map import SRLevel
from .structure import StructureEvent, SwingFailurePattern, SwingPoint
from .trendlines import SwingTrendline
from .waves import WaveCount
from .smc_luxalgo import (
    SmcEqualLevel,
    SmcFairValueGap,
    SmcOrderBlock,
    SmcPriorPeriodLevel,
    SmcStrongWeakLevel,
    SmcStructureEvent as SmcEvent,
    SmcZone,
)
from .trend_matrix import TrendMatrixResult

_OVERLAY_COLORS = {
    "sma10": "#9ecae1",
    "sma30": "#4292c6",
    "sma60": "#08519c",
    "sma180": "#08306b",
    "ema10": "#a1d99b",
    "ema30": "#41ab5d",
    "ema60": "#238b45",
    "ema180": "#00441b",
    "vwap": "#9467bd",
    "vwap_upper": "#9467bd",
    "vwap_lower": "#9467bd",
    "avwap": "#8c564b",
    "bb_mid": "#ff7f0e",
    "bb_upper": "#ff7f0e",
    "bb_lower": "#ff7f0e",
}
# Per-column dash style for `_add_price_overlays` -- default "solid" via
# `.get(col, "solid")`. Only the VWAP/Bollinger Band edges need this; a
# shaded `fill=` between them was deliberately avoided since this app
# applies `rangebreaks` to every chart, and there's a confirmed Plotly
# limitation where `fill=` renders a spurious diagonal once rangebreaks are
# applied (hit earlier with the Trend Matrix indicator's trailing-stop fill).
_OVERLAY_DASH = {
    "vwap_upper": "dot",
    "vwap_lower": "dot",
    "bb_upper": "dot",
    "bb_lower": "dot",
}
# Overlays whose accumulation genuinely restarts at each session boundary,
# so the line must break there rather than connect across it (see
# `_xy_with_session_breaks`). Only VWAP qualifies: on intraday bars it
# resets every session (`chart_service` passes `reset_period="D"`), so a
# connector would join the end of one session's accumulation to the start of
# the next -- unrelated values, drawn as a near-vertical jump once
# `_apply_rangebreaks` compresses the gap.
#
# Everything else here is a *continuously rolling* window (SMA/EMA/Bollinger
# roll straight through the overnight gap; AVWAP accumulates from one fixed
# anchor). Their value at a session's first bar follows directly from the
# previous session's bars, so breaking the line would carve one continuous
# indicator into a row of disconnected fragments -- one per trading day,
# which is why it showed up as "broken" lines on low timeframes and was
# invisible on daily bars.
_OVERLAY_RESETS_EACH_SESSION = {"vwap", "vwap_upper", "vwap_lower"}
_SWING_BUCKET_COLORS = {"bullish": "#1a9850", "bearish": "#d73027", "neutral": "#666666"}
_EVENT_COLORS = {"BOS": "#0e9594", "ChoCH": "#e5484d"}
_EVENT_DASH = {"BOS": "solid", "ChoCH": "dash"}
_LEVEL_DIRECTION_COLORS = {"long": "#1a9850", "short": "#d73027"}
_STRENGTH_COLORS = {"strong": "#1a1a1a", "weak": "#999999"}
# matplotlib linestyle -> Plotly shape "dash" value, so pd_array.ZONE_STYLES'
# per-kind linestyle can be reused verbatim for the Plotly renderer too.
_MPL_TO_PLOTLY_DASH = {"-": "solid", "--": "dash", ":": "dot", "-.": "dashdot"}


def _swing_bucket(label: str | None) -> str:
    if label in ("HH", "HL"):
        return "bullish"
    if label in ("LH", "LL"):
        return "bearish"
    return "neutral"


def _xy_with_session_breaks(dates, values) -> tuple[list, list]:
    """(x, y) for a continuous line series, with an explicit NaN inserted
    at each intraday session boundary.

    `_apply_rangebreaks` hides the overnight/weekend gap by compressing
    that stretch of the x-axis to near-zero width -- but compressing the
    *axis* doesn't stop a `Scatter` "lines" trace from still drawing a
    straight segment connecting the last bar of one session to the first
    bar of the next. Once that gap is compressed, the connecting segment
    renders as a sharp, near-vertical "broken-looking" spike at every
    session boundary -- one per trading day on intraday data, which is why
    it's far more noticeable on lower timeframes than on daily bars.
    Candlesticks aren't affected (each candle draws independently), but any
    plain line series is: this repo's price overlays (SMA/EMA/VWAP), the
    RSI/MACD/CVD sub-chart lines, and the MS Trend Matrix trailing stop all
    share this fix.

    The inserted NaN sits at the midpoint of the real gap -- which
    `_apply_rangebreaks` hides entirely, so it costs zero visible plot
    width -- and relies on Plotly's default `connectgaps=False` to turn it
    into a real break instead of a connector.

    Args:
        dates: a DatetimeIndex (or anything exposing `.time`/`.normalize()`
            per element, e.g. an actual `pd.DatetimeIndex` slice).
        values: same length as `dates`.
    """
    dates = pd.DatetimeIndex(dates)
    if len(set(dates.time)) <= 1:
        return list(dates), list(values)  # daily-or-coarser bars -- no intraday session gap to break at

    xs: list = []
    ys: list = []
    prev_date = None
    for date, value in zip(dates, values):
        if prev_date is not None and date.normalize() != prev_date.normalize():
            xs.append(prev_date + (date - prev_date) / 2)
            ys.append(float("nan"))
        xs.append(date)
        ys.append(value)
        prev_date = date
    return xs, ys


def _line_xy_with_session_breaks(df: pd.DataFrame, col: str) -> tuple[list, list]:
    """`_xy_with_session_breaks` for an entire df column -- see that
    function's docstring for the rationale."""
    return _xy_with_session_breaks(df.index, df[col])


def _add_price_overlays(fig: go.Figure, df: pd.DataFrame, row: int) -> None:
    for col, color in _OVERLAY_COLORS.items():
        if col in df.columns and df[col].notna().any():
            if col in _OVERLAY_RESETS_EACH_SESSION:
                xs, ys = _line_xy_with_session_breaks(df, col)
            else:
                xs, ys = list(df.index), list(df[col])
            dash = _OVERLAY_DASH.get(col, "solid")
            fig.add_trace(
                go.Scatter(x=xs, y=ys, mode="lines", name=col, line=dict(width=1.3, color=color, dash=dash)),
                row=row, col=1,
            )


def _add_swings(fig: go.Figure, swings: list[SwingPoint], row: int) -> None:
    buckets: dict[str, list[SwingPoint]] = {"bullish": [], "bearish": [], "neutral": []}
    for s in swings:
        buckets[_swing_bucket(s.label)].append(s)

    names = {"bullish": "Bullish swing (HH/HL)", "bearish": "Bearish swing (LH/LL)", "neutral": "Swing (H/L)"}
    for bucket, pts in buckets.items():
        if not pts:
            continue
        fig.add_trace(
            go.Scatter(
                x=[s.date for s in pts],
                y=[s.price for s in pts],
                mode="markers+text",
                text=[s.label for s in pts],
                textposition=["top center" if s.type == "H" else "bottom center" for s in pts],
                textfont=dict(size=9, color=_SWING_BUCKET_COLORS[bucket]),
                marker=dict(size=6, color=_SWING_BUCKET_COLORS[bucket]),
                name=names[bucket],
                hovertemplate="%{text}: %{y:.2f}<extra></extra>",
            ),
            row=row, col=1,
        )


_LABEL_CLEARANCE_PX = 10  # vertical pixel gap keeping text off the candles/line it annotates


def _add_swing_strength_labels(fig: go.Figure, strengths: list, row: int) -> None:
    """Label each swing point Strong/Weak High/Low, per
    `scanning.structure_ext.classify_swing_strength`'s "aggressive, decisive
    rejection" vs "several bars testing the same area" scoring. Takes a
    loosely-typed `list` (not a concrete `SwingStrength` import) since `core`
    doesn't depend on `scanning` (scanning depends on core, not the reverse)
    -- same convention already used for `trade_levels`.

    `yshift` (a pixel offset, not a data-coordinate one) pushes the label
    clear of the swing candle itself -- `yanchor` alone only controls which
    edge of the text box sits at the swing's exact price, which isn't enough
    separation on its own to avoid overlapping the candle's wick.
    """
    for s in strengths:
        swing = s.swing
        is_high = swing.type == "H"
        text = f"{s.label.capitalize()} {'High' if is_high else 'Low'}"
        color = _STRENGTH_COLORS.get(s.label, "#666666")
        fig.add_annotation(
            x=swing.date, y=swing.price, text=text, showarrow=False,
            xanchor="left", yanchor="bottom" if is_high else "top",
            yshift=_LABEL_CLEARANCE_PX if is_high else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=9), row=row, col=1,
        )


def _add_structural_protection_labels(fig: go.Figure, swings: list[SwingPoint], labels: list[str], row: int) -> None:
    """Label each swing point Strong/Weak High/Low by *structural
    protection* (`structure.classify_structural_protection`) -- a distinct
    signal from `_add_swing_strength_labels`' rejection-aggression scoring,
    so this gets its own marker style (a small triangle) rather than
    reusing that function's plain-text convention, to keep the two visually
    distinguishable when both are shown at once.
    """
    for swing, label in zip(swings, labels):
        is_high = swing.type == "H"
        text = f"{label.capitalize()} {'High' if is_high else 'Low'} (structure)"
        color = _STRENGTH_COLORS.get(label, "#666666")
        fig.add_annotation(
            x=swing.date, y=swing.price, text=text, showarrow=False,
            xanchor="right", yanchor="bottom" if is_high else "top",
            yshift=_LABEL_CLEARANCE_PX if is_high else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=8, family="monospace"), row=row, col=1,
        )


# SFP at resting liquidity (see core.sfp_liquidity). A deliberately louder
# colour than plain SFP's purple: the whole claim of Lesson 13 is that these
# are the sweeps worth looking at, so they must not disappear into the
# hundreds of ordinary SFPs when both overlays are on.
_COMBO_COLOR = "#d35400"


def _add_sfp_liquidity_combos(fig: go.Figure, combos: list, row: int) -> None:
    """Mark each SFP that landed on an unswept liquidity pool (Lesson 13).

    Filled once the next bar confirms it and hollow while it hasn't, the same
    device `_add_swing_failure_patterns` uses -- the two overlays are read
    together, so confirmation has to mean the same thing in both. Triple
    conviction (an order block or FVG in the swept wick's path) takes a
    larger marker and says so in the legend.
    """
    groups = {}
    for c in combos:
        groups.setdefault((c.conviction, c.confirmed), []).append(c)

    for (conviction, confirmed), pts in sorted(groups.items()):
        label = f"SFP+Liquidity ({conviction}, {'confirmed' if confirmed else 'unconfirmed'})"
        fig.add_trace(
            go.Scatter(
                x=[c.date for c in pts],
                y=[c.level for c in pts],
                mode="markers+text",
                text=["SFP+L"] * len(pts),
                textposition=["bottom center" if c.direction == "short" else "top center" for c in pts],
                textfont=dict(size=8, color=_COMBO_COLOR),
                marker=dict(
                    size=14 if conviction == "triple" else 11,
                    symbol=["triangle-down" if c.direction == "short" else "triangle-up" for c in pts],
                    color=_COMBO_COLOR if confirmed else "rgba(0,0,0,0)",
                    line=dict(color=_COMBO_COLOR, width=1.6),
                ),
                name=label,
                customdata=[[c.side, c.pool_size, c.wick_extreme] for c in pts],
                hovertemplate=(
                    "Swept %{y:.2f} (%{customdata[0]}, pool x%{customdata[1]})"
                    "<br>wick to %{customdata[2]:.2f}<extra></extra>"
                ),
            ),
            row=row, col=1,
        )


def _add_swing_failure_patterns(fig: go.Figure, sfps: list[SwingFailurePattern], row: int) -> None:
    """Mark each Swing Failure Pattern (a wick past a prior swing level
    that closes back inside) with a small triangle at the sweeping candle's
    extreme, labeled "SFP" -- solid once the next bar confirms it (per the
    lesson's "next candle should not push past the swept level again"),
    hollow while still unconfirmed.
    """
    for kind, pts in (
        ("confirmed", [s for s in sfps if s.confirmed]),
        ("unconfirmed", [s for s in sfps if not s.confirmed]),
    ):
        if not pts:
            continue
        fig.add_trace(
            go.Scatter(
                x=[s.date for s in pts],
                y=[s.swept_level for s in pts],
                mode="markers+text",
                text=["SFP"] * len(pts),
                textposition=["bottom center" if s.type == "bearish" else "top center" for s in pts],
                textfont=dict(size=8, color="#8e44ad"),
                marker=dict(
                    size=8,
                    symbol=["triangle-down" if s.type == "bearish" else "triangle-up" for s in pts],
                    color="#8e44ad" if kind == "confirmed" else "rgba(0,0,0,0)",
                    line=dict(color="#8e44ad", width=1.2),
                ),
                name=f"SFP ({kind})",
                hovertemplate="Swept %{y:.2f}<extra></extra>",
            ),
            row=row, col=1,
        )


def _add_entry_markers(fig: go.Figure, entry_markers: list[tuple], row: int) -> None:
    """Mark a zone's aggressive ("A") and conservative ("C") entry prices
    (`pd_array.zone_entry_prices`) just left of the zone's start -- Lesson
    3's "enter on touch" vs "wait for confirmation" entry styles, applied
    to whichever Order Block / Breaker Block zones are already on the
    chart. Chart annotation only, not a backtestable fill.
    """
    for zone, prices in entry_markers:
        color = _LEVEL_DIRECTION_COLORS.get("long" if zone.type == "bullish" else "short", "#666666")
        if prices.get("aggressive") is not None:
            fig.add_annotation(
                x=zone.start_date, y=prices["aggressive"], text="A", showarrow=False,
                xanchor="right", yanchor="middle", xshift=-4,
                font=dict(color=color, size=9, family="monospace"), row=row, col=1,
            )
        if prices.get("conservative") is not None:
            fig.add_annotation(
                x=zone.start_date, y=prices["conservative"], text="C", showarrow=False,
                xanchor="right", yanchor="middle", xshift=-14,
                font=dict(color=color, size=9, family="monospace"), row=row, col=1,
            )


def _add_events(fig: go.Figure, events: list[StructureEvent], row: int) -> None:
    """BOS drawn as a solid line, ChoCH as a dashed line, each labeled with a
    plain text annotation -- matches the reference SMC-style chart's
    minimalist structure-line convention.

    The label sits above the line's midpoint (bullish) or below it
    (bearish), not at the break bar itself -- `yshift` gives it real pixel
    clearance from the line, and the midpoint x-position keeps it away from
    both the origin swing candle and the break candle, either of which could
    sit directly under an end-of-line label.
    """
    for e in events:
        color = _EVENT_COLORS.get(e.label, "#555555")
        dash = _EVENT_DASH.get(e.label, "dash")
        fig.add_shape(
            type="line", x0=e.level_date, x1=e.date, y0=e.price, y1=e.price,
            line=dict(color=color, dash=dash, width=1.3), row=row, col=1,
        )
        midpoint = e.level_date + (e.date - e.level_date) / 2
        fig.add_annotation(
            x=midpoint, y=e.price, text=e.label, showarrow=False,
            xanchor="center", yanchor="bottom" if e.direction == "bullish" else "top",
            yshift=_LABEL_CLEARANCE_PX if e.direction == "bullish" else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=10), row=row, col=1,
        )


# Matches the Pine script's own default bullColor/bearColor RGB values.
_TREND_MATRIX_COLORS = {"bullish": "#34e67e", "bearish": "#ff52f1"}


def _add_trend_matrix_flips(fig: go.Figure, flips: list, row: int) -> None:
    """BigBeluga "MS Trend Matrix"'s ChoCh flips: a solid line from the
    crossed pivot's own bar to the crossover bar, labeled "ChoCh (up arrow)"/
    "ChoCh (down arrow)" -- every flip in this model is labeled ChoCh (there's no
    BOS/continuation concept here, unlike `_add_events`).
    """
    for f in flips:
        color = _TREND_MATRIX_COLORS[f.direction]
        is_bullish = f.direction == "bullish"
        fig.add_shape(
            type="line", x0=f.level_date, x1=f.date, y0=f.price, y1=f.price,
            line=dict(color=color, dash="solid", width=2), row=row, col=1,
        )
        midpoint = f.level_date + (f.date - f.level_date) / 2
        fig.add_annotation(
            x=midpoint, y=f.price, text="ChoCh ↑" if is_bullish else "ChoCh ↓", showarrow=False,
            xanchor="center", yanchor="bottom" if is_bullish else "top",
            yshift=_LABEL_CLEARANCE_PX if is_bullish else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=10), row=row, col=1,
        )


def _add_trend_matrix_targets(fig: go.Figure, hit_targets: list, active_target, last_date, row: int) -> None:
    """The "infinite target" ladder: each hit target becomes a dashed line
    from the trend's start to the bar it was hit, labeled with its %
    return (bullish always shows a "+", bearish keeps its natural "-" --
    same asymmetric formatting the Pine source uses). The still-open
    target projects forward as a solid line to the chart's last bar --
    Pine projects a fixed `bar_index + 10` into the future instead, which
    doesn't apply to a static historical chart with no bars beyond the
    data it was given.
    """
    for t in hit_targets:
        color = _TREND_MATRIX_COLORS[t.direction]
        fig.add_shape(
            type="line", x0=t.trend_start, x1=t.hit_date, y0=t.price, y1=t.price,
            line=dict(color=color, dash="dash", width=1), row=row, col=1,
        )
        sign = "+" if t.direction == "bullish" else ""
        fig.add_annotation(
            x=t.trend_start, y=t.price, text=f"{sign}{t.percent:.2f}%", showarrow=False,
            xanchor="left", yanchor="bottom",
            font=dict(color=color, size=9), row=row, col=1,
        )

    if active_target is not None:
        color = _TREND_MATRIX_COLORS[active_target.direction]
        fig.add_shape(
            type="line", x0=active_target.trend_start, x1=last_date,
            y0=active_target.price, y1=active_target.price,
            line=dict(color=color, dash="solid", width=1),
            opacity=1.0 if active_target.is_first_since_flip else 0.4,
            row=row, col=1,
        )


def _add_trend_matrix_trailing_stop(fig: go.Figure, df: pd.DataFrame, trend_matrix: TrendMatrixResult, row: int) -> None:
    """The ATR "chandelier" trailing stop, colored per the direction active
    at each bar -- rendered as one Scatter trace per contiguous same-
    direction run (Plotly has no native per-point line-color blending).
    `trailing_stop` already carries a NaN on each flip bar (hiding the stop
    there, same as the source's `not directionChange` gate).

    Deliberately *not* shaded to price the way the Pine source's
    `fill(plot_price, plot_stop, ...)` does: Plotly's fill (`tonexty`,
    `toself`, and even a raw shape `path`) all render a spurious straight
    diagonal instead of hugging price bar-by-bar once `_apply_rangebreaks`
    is in play -- a confirmed Plotly limitation when a fill trace's x-axis
    has rangebreaks, not something fixable from this side. The line itself
    (the actually load-bearing part) is unaffected and renders correctly.
    """
    stop, direction = trend_matrix.trailing_stop, trend_matrix.direction

    seg_dates: list = []
    seg_stop: list = []
    current_dir: bool | None = None

    def flush():
        if not seg_dates:
            return
        color = _TREND_MATRIX_COLORS["bullish" if current_dir else "bearish"]
        xs, ys = _xy_with_session_breaks(seg_dates, seg_stop)
        fig.add_trace(
            go.Scatter(x=xs, y=ys, mode="lines", name="MS Trailing Stop", showlegend=False, line=dict(color=color, width=2)),
            row=row, col=1,
        )

    for date in df.index:
        d = bool(direction.loc[date])
        if current_dir is None:
            current_dir = d
        if d != current_dir:
            flush()
            seg_dates, seg_stop = [], []
            current_dir = d
        seg_dates.append(date)
        seg_stop.append(stop.loc[date])
    flush()


def _add_trend_matrix(fig: go.Figure, df: pd.DataFrame, trend_matrix: TrendMatrixResult, row: int, *, show_stop: bool = True) -> None:
    """Combined renderer for BigBeluga's "Market Structure Trend Matrix"
    -- a faithful port of that Pine indicator (see `core.trend_matrix`),
    not a variant of this repo's own BOS/ChoCH structure model. Overlaid
    on the price panel, matching the source script's `overlay=true`.
    """
    if show_stop:
        _add_trend_matrix_trailing_stop(fig, df, trend_matrix, row)
    _add_trend_matrix_flips(fig, trend_matrix.flips, row)
    _add_trend_matrix_targets(fig, trend_matrix.hit_targets, trend_matrix.active_target, df.index[-1], row)


def _add_trend_projection(fig: go.Figure, trend_projection: LinearTrendResult, row: int) -> None:
    """`core.indicators.linear_trend_projection`'s fitted line (solid, over
    the lookback window it was fit on) plus its forward projection (dashed,
    same color) -- one shared trace color since it's a single line, just
    drawn in two segments.
    """
    color = "#e377c2"
    fig.add_trace(
        go.Scatter(
            x=trend_projection.fit_dates, y=trend_projection.fit_values,
            mode="lines", name="Trend projection (fit)", line=dict(width=1.5, color=color),
        ),
        row=row, col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=trend_projection.projection_dates, y=trend_projection.projection_values,
            mode="lines", name="Trend projection (forecast)", line=dict(width=1.5, color=color, dash="dash"),
        ),
        row=row, col=1,
    )


# Elliott wave counts (see core.waves). Colour follows the direction pair
# every other level overlay uses.
_WAVE_COLORS = {"bullish": _LEVEL_DIRECTION_COLORS["long"], "bearish": _LEVEL_DIRECTION_COLORS["short"]}

# Legend prefix and line dash per count kind. A map rather than a chain of
# `== "diagonal"` comparisons so a new kind cannot silently inherit the
# impulse styling and pass for a clean count -- both documented exceptions
# (rule 3 for diagonals, the wave-5 progress test for truncations) have to
# be visible as such. Every prefix keeps the "Wave " stem the legend
# selectors rely on.
_WAVE_KIND_STYLE = {
    "impulse": ("Wave count", "solid"),
    "diagonal": ("Wave diagonal", "dot"),
    "truncated": ("Wave truncated", "dashdot"),
}


def _add_wave_count(fig: go.Figure, count: WaveCount, row: int) -> None:
    """One Elliott count as a labelled polyline through its six pivots.

    Unlike every other overlay here this is a `lines+markers+text` trace:
    `_add_swings` labels points without connecting them, and
    `_add_swing_trendlines` connects two points without labelling them. A
    wave count needs both at once -- the zig-zag shape is most of the
    information, and it is meaningless without knowing which vertex is
    wave 3.

    Labels sit above highs and below lows, the same per-point `textposition`
    device `_add_swings` uses, which also keeps them clear of that overlay's
    own HH/HL text when both are switched on.
    """
    color = _WAVE_COLORS.get(count.direction, "#666666")
    prefix, dash = _WAVE_KIND_STYLE.get(count.kind, _WAVE_KIND_STYLE["impulse"])
    name = f"{prefix} ({count.score:.2f})"
    if count.extended_wave:
        name += f" \u00b7 W{count.extended_wave} extended"
    # How far wave 5 fell short is the whole content of a truncation, so it
    # belongs in the legend beside the score rather than only in the ratios.
    shortfall = count.ratios.get("w5_shortfall", 0.0)
    if count.kind == "truncated" and shortfall == shortfall:
        name += f" \u00b7 missed by {shortfall:.0%}"

    # A point is a high when it sits above the one before it; the origin
    # takes the opposite side from wave 1 so its label never lands on the
    # line itself.
    prices = [p.price for p in count.points]
    is_high = [prices[1] < prices[0]] + [prices[i] > prices[i - 1] for i in range(1, len(prices))]

    fig.add_trace(
        go.Scatter(
            x=[p.date for p in count.points],
            y=prices,
            mode="lines+markers+text",
            text=[p.label for p in count.points],
            textposition=["top center" if h else "bottom center" for h in is_high],
            textfont=dict(size=11, color=color),
            marker=dict(size=7, color=color),
            line=dict(width=1.6, color=color, dash=dash),
            name=name,
            hovertemplate="Wave %{text}: %{y:.2f}<extra></extra>",
        ),
        row=row, col=1,
    )


def _add_swing_trendlines(fig: go.Figure, swing_trendlines: list[SwingTrendline], row: int) -> None:
    """`core.trendlines.find_swing_trendlines`'s output -- one line per
    trendline, extended forward to the chart's last bar. Support draws green
    and resistance red, matching this file's `_LEVEL_DIRECTION_COLORS`
    convention (support is where you'd look to go long). Either can slope
    in either direction -- see that module's docstring.
    """
    for line in swing_trendlines:
        color = _LEVEL_DIRECTION_COLORS.get("long" if line.kind == "support" else "short", "#666666")
        fig.add_trace(
            go.Scatter(
                x=[line.start_date, line.end_date], y=[line.start_price, line.end_price],
                mode="lines", name=f"{line.kind.capitalize()} trendline", line=dict(width=1.5, color=color),
            ),
            row=row, col=1,
        )


@dataclass(kw_only=True)
class TradeMarker:
    """One executed trade, positioned at the price it actually filled at.

    A rendering input contract rather than a domain model -- `core` stays
    independent of `portfolio`, so `dashboard_api.chart_service` maps the
    ledger's rows onto this.
    """
    date: object
    side: str  # "BUY" | "SELL"
    shares: float
    price: float


_TRADE_COLORS = {"BUY": _LEVEL_DIRECTION_COLORS["long"], "SELL": _LEVEL_DIRECTION_COLORS["short"]}


def _add_trade_markers(fig: go.Figure, df: pd.DataFrame, trades: list[TradeMarker], row: int) -> None:
    """Your own executed buys/sells on the price panel: a triangle at the
    fill price, labelled with the share count.

    Placed at the fill price rather than at the candle's close, so a fill
    that landed badly inside the bar's range is visible as exactly that.

    Each trade is snapped to the nearest bar on the chart. Trade dates are
    plain dates while an intraday chart's index is timestamps, so an
    unsnapped date lands at midnight -- inside the overnight gap that
    `_apply_rangebreaks` compresses away, which would hide the marker
    entirely. Trades outside the loaded window are dropped by the caller.
    """
    if not trades or df.empty:
        return

    index = pd.DatetimeIndex(df.index)
    # OHLCV bars carry an exchange timezone while a ledger's trade_date is a
    # plain date, and pandas refuses to compare the two. Snap against a naive
    # copy, then plot the index's own (possibly tz-aware) value.
    lookup = index.tz_localize(None) if index.tz is not None else index

    buckets: dict[str, list[tuple]] = {"BUY": [], "SELL": []}
    for trade in trades:
        side = trade.side.upper()
        if side not in buckets:
            continue
        stamp = pd.Timestamp(trade.date)
        if stamp.tzinfo is not None:
            stamp = stamp.tz_localize(None)
        position = lookup.get_indexer([stamp], method="nearest")[0]
        if position < 0:
            continue
        buckets[side].append((index[position], float(trade.price), float(trade.shares)))

    for side, points in buckets.items():
        if not points:
            continue
        buy = side == "BUY"
        fig.add_trace(
            go.Scatter(
                x=[x for x, _, _ in points],
                y=[y for _, y, _ in points],
                mode="markers+text",
                text=[f"{shares:g}" for _, _, shares in points],
                # Buys sit under the fill, sells above it, so a round trip on
                # neighbouring bars doesn't stack two labels on one point.
                textposition="bottom center" if buy else "top center",
                textfont=dict(size=9, color=_TRADE_COLORS[side]),
                marker=dict(
                    size=11,
                    color=_TRADE_COLORS[side],
                    symbol="triangle-up" if buy else "triangle-down",
                    line=dict(width=1, color="#ffffff"),
                ),
                name=f"{side.capitalize()} ({len(points)})",
                customdata=[shares for _, _, shares in points],
                hovertemplate=f"{side.capitalize()} %{{customdata:g}} @ %{{y:.4f}}<extra></extra>",
            ),
            row=row, col=1,
        )


# Candlestick patterns (see core.patterns.candlestick_patterns). Bullish
# draws green and bearish red, reusing the repo's existing direction pair.
_PATTERN_COLORS = {"bullish": _LEVEL_DIRECTION_COLORS["long"], "bearish": _LEVEL_DIRECTION_COLORS["short"]}
# Same idea as _ZONE_STRENGTH_OPACITY: the detector's own strength grading
# drives how solid the box reads, so a Marubozu doesn't shout as loudly as
# a Morning Star.
_PATTERN_STRENGTH_OPACITY = {"weak": 0.10, "moderate": 0.18, "strong": 0.30}
# Only the most recent N hits get a text label. Boxes are cheap to overlay
# but text is not: a common pattern fires dozens of times across a window
# (48 Spinning Tops on one 265-bar chart), and the labels then collide into
# an unreadable stripe. Everything keeps its box, and the hover trace below
# names every occurrence regardless of whether it was labelled.
_PATTERN_LABEL_LIMIT = 10


def _add_candlestick_patterns(
    fig: go.Figure, df: pd.DataFrame, patterns: list[PatternResult], row: int,
) -> None:
    """Bounding box per detected pattern, spanning its own candles wick to
    wick, plus a label on the most recent few and a hover marker on all.

    Boxes are `add_shape` rects rather than a filled Scatter -- the latter
    renders a spurious diagonal once `_apply_rangebreaks` is applied (see
    `_add_trend_matrix_trailing_stop`). `layer="below"` keeps the candles
    readable on top, matching every other zone renderer here.
    """
    if not patterns:
        return

    # Half a bar of padding either side, so the box encloses the outer edges
    # of its first and last candle instead of stopping at their centres.
    index = pd.DatetimeIndex(df.index)
    pad = (pd.Series(index).diff().median() / 2) if len(index) >= 2 else pd.Timedelta(0)

    labelled = set()
    for hit in sorted(patterns, key=lambda p: p.date, reverse=True)[:_PATTERN_LABEL_LIMIT]:
        labelled.add((hit.date, hit.pattern_name))

    buckets: dict[str, list[PatternResult]] = {"bullish": [], "bearish": []}
    for hit in patterns:
        color = _PATTERN_COLORS.get(hit.signal_type)
        if color is None:
            continue  # neutral patterns aren't surfaced as chart overlays
        indices = hit.candle_indices or []
        if not indices:
            continue
        start, end = indices[0], indices[-1]
        if start < 0 or end >= len(df):
            continue

        span = df.iloc[start:end + 1]
        top, bottom = float(span["high"].max()), float(span["low"].min())
        fig.add_shape(
            type="rect",
            x0=index[start] - pad, x1=index[end] + pad, y0=bottom, y1=top,
            fillcolor=color,
            opacity=_PATTERN_STRENGTH_OPACITY.get(hit.strength, 0.18),
            line=dict(color=color, width=1.0),
            layer="below",
            row=row, col=1,
        )

        if (hit.date, hit.pattern_name) in labelled:
            # Bullish reads from below the box, bearish from above, so text
            # never lands on the candles it describes.
            above = hit.signal_type == "bearish"
            fig.add_annotation(
                x=index[start] + (index[end] - index[start]) / 2,
                y=top if above else bottom,
                text=hit.pattern_name,
                showarrow=False,
                xanchor="center",
                yanchor="bottom" if above else "top",
                yshift=_LABEL_CLEARANCE_PX if above else -_LABEL_CLEARANCE_PX,
                font=dict(color=color, size=9),
                row=row, col=1,
            )

        buckets[hit.signal_type].append(hit)

    # Shapes carry neither hover nor a legend entry, so a near-invisible
    # marker per hit gives every pattern -- labelled or not -- a name on
    # hover and a clickable legend toggle. Same device as `_add_swings`.
    for signal, hits in buckets.items():
        if not hits:
            continue
        fig.add_trace(
            go.Scatter(
                x=[h.date for h in hits],
                y=[float(df["high"].iloc[h.candle_indices[-1]]) for h in hits],
                mode="markers",
                marker=dict(size=6, color=_PATTERN_COLORS[signal], opacity=0.35, symbol="square"),
                text=[h.pattern_name for h in hits],
                name=f"{signal.capitalize()} pattern",
                hovertemplate="%{text}<extra></extra>",
            ),
            row=row, col=1,
        )


# ---------------------------------------------------------------------------
# LuxAlgo "Smart Money Concepts" -- see core.smc_luxalgo for the detection
# side. Colors below are the source script's own defaults.
# ---------------------------------------------------------------------------
_SMC_BULLISH_COLOR = "#089981"
_SMC_BEARISH_COLOR = "#F23645"
_SMC_INTERNAL_OB_COLORS = {"bullish": "#3179f5", "bearish": "#f77c80"}
_SMC_SWING_OB_COLORS = {"bullish": "#1848cc", "bearish": "#b22833"}
_SMC_FVG_COLORS = {"bullish": "#00ff68", "bearish": "#ff0008"}
_SMC_ZONE_COLORS = {"premium": "#F23645", "discount": "#089981", "equilibrium": "#878b94"}


def _add_smc_structure(fig: go.Figure, events: list[SmcEvent], row: int, *, internal: bool) -> None:
    """Internal (dashed) or swing (solid) structure BOS/ChoCH -- same
    continuation-vs-reversal labeling as `_add_events`, just fed by
    `core.smc_luxalgo.detect_structure_events` instead.
    """
    dash = "dash" if internal else "solid"
    for e in events:
        color = _SMC_BULLISH_COLOR if e.direction == "bullish" else _SMC_BEARISH_COLOR
        fig.add_shape(
            type="line", x0=e.level_date, x1=e.date, y0=e.price, y1=e.price,
            line=dict(color=color, dash=dash, width=1 if internal else 1.3), row=row, col=1,
        )
        midpoint = e.level_date + (e.date - e.level_date) / 2
        fig.add_annotation(
            x=midpoint, y=e.price, text=e.label, showarrow=False,
            xanchor="center", yanchor="bottom" if e.direction == "bullish" else "top",
            yshift=_LABEL_CLEARANCE_PX if e.direction == "bullish" else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=9 if internal else 10), row=row, col=1,
        )


def _add_smc_order_blocks(fig: go.Figure, blocks: list[SmcOrderBlock], row: int, *, internal: bool) -> None:
    """Internal/swing order block boxes -- LuxAlgo anchors each to the
    single most-extreme candle across the whole impulse leg (see
    `core.smc_luxalgo.find_order_blocks`), unlike `core.pd_array`'s "last
    opposite candle" rule, and always extends to the chart's last bar
    until mitigated (mitigated blocks are dropped outright, not faded).
    """
    colors = _SMC_INTERNAL_OB_COLORS if internal else _SMC_SWING_OB_COLORS
    for b in blocks:
        color = colors[b.bias]
        fig.add_shape(
            type="rect", x0=b.start_date, x1=b.end_date, y0=b.bottom, y1=b.top,
            fillcolor=color, opacity=0.20, line_width=0, layer="below", row=row, col=1,
        )


# Resting buyside/sellside liquidity (see core.liquidity). Colour follows
# the EQH/EQL pairing already used by `_add_smc_equal_highs_lows`: buyside
# sits ABOVE price and is where a rally runs out, so it takes the bearish
# red; sellside takes the bullish green. The names read backwards against
# that -- "buyside" is red -- but matching every other level overlay in this
# file matters more than matching the word.
_LIQUIDITY_COLORS = {"buyside": _SMC_BEARISH_COLOR, "sellside": _SMC_BULLISH_COLOR}
_LIQUIDITY_LABELS = {"buyside": "BSL", "sellside": "SSL"}


def _add_liquidity_levels(fig: go.Figure, levels: list[LiquidityLevel], x1, row: int) -> None:
    """Resting liquidity as a horizontal line per level, and swept liquidity
    faded and stopped at the bar that took it.

    Same terminate-vs-project shape as `_add_trend_matrix_targets`: a level
    still resting runs to `x1` (the chart's last bar) because those orders
    are still sitting there; a swept one stops at its sweep bar. Drawn with
    `add_shape` rather than `add_hline`, which would span the full x-domain
    and draw the level back before the swing that created it.

    Line width carries `pool_size` -- stops stack at a double top, so a
    multi-swing pool is a fatter target. A level taken by a close through
    fades further than one merely wicked: the wick left the level defended,
    the close spent it.
    """
    for level in levels:
        color = _LIQUIDITY_COLORS[level.side]
        fig.add_shape(
            type="line",
            x0=level.start_date, x1=level.end_date, y0=level.price, y1=level.price,
            line=dict(
                color=color,
                dash="solid" if not level.swept else "dot",
                width=min(1.0 + 0.6 * level.pool_size, 3.0),
            ),
            opacity=1.0 if not level.swept else (0.35 if level.swept_kind == "wick" else 0.2),
            row=row, col=1,
        )

        # Only resting levels are labelled. Swept ones are history, and their
        # right edge sits mid-chart where a label would land on the candles.
        if level.swept:
            continue
        text = _LIQUIDITY_LABELS[level.side]
        if level.pool_size > 1:
            text += f" x{level.pool_size}"
        fig.add_annotation(
            x=x1, y=level.price, text=text, showarrow=False,
            xanchor="left", yanchor="middle",
            # Nudged clear of the MTF / previous-week / strong-weak labels,
            # which all sit at this same right edge.
            xshift=28,
            font=dict(color=color, size=9), row=row, col=1,
        )


_SR_ROLE_COLORS = {"support": _SMC_BULLISH_COLOR, "resistance": _SMC_BEARISH_COLOR}
# Dash carries the timeframe a level came from, so the higher-timeframe
# backbone reads at a glance without another legend entry per tier.
_SR_TIMEFRAME_DASH = {"1d": "solid", "4h": "dash", "chart": "dot"}
_SR_TIMEFRAME_TAGS = {"1d": "D", "4h": "4H", "chart": "TF"}


# Nodes are read against the volume histogram beside them, so they take its
# neutral tone rather than a directional colour -- an HVN is not bullish or
# bearish, it is a shelf.
_HVN_COLOR = "#5b7c99"
_LVN_COLOR = "#b0733a"


# A wave entry is a zone plus the level that kills it, so the two are drawn in
# deliberately different weights: the zone is a soft band, the invalidation a
# hard line. The lesson's whole claim is that the invalidation is the objective
# part of the idea, so it must never read as the fainter of the two.
_WAVE_ENTRY_COLORS = {"long": _SMC_BULLISH_COLOR, "short": _SMC_BEARISH_COLOR}
_WAVE_ENTRY_LABELS = {"wave_two": "W2", "wave_four": "W4", "correction_c": "C"}


# The range itself is neutral -- it is terrain, not a signal. The break takes a
# direction colour, and a failed break is drawn in the colour of the reversal
# it implies rather than the break it was.
_OR_RANGE_COLOR = "#8d8d8d"


# Channels take a neutral colour: the pattern is terrain. Only a *wedge* gets a
# directional tint, and only because the lesson gives wedges a stated bias --
# which the measurement then showed is really about slope, not convergence.
_CHANNEL_COLOR = "#8c7ae6"
_CHANNEL_BIAS_COLORS = {"bullish": _SMC_BULLISH_COLOR, "bearish": _SMC_BEARISH_COLOR}


def _add_channel(fig: go.Figure, channel, df: pd.DataFrame, row: int) -> None:
    """The two bounding lines of a channel or wedge (lesson 18).

    Drawn from `knowable_at`, not from the pattern's first touch. The lines
    rest on pivots including the most recent one, so a line drawn back across
    its own span shows a pattern nobody could have seen forming -- the same
    reason wave entry zones start where they became computable.
    """
    colour = _CHANNEL_BIAS_COLORS.get(channel.bias or "", _CHANNEL_COLOR)
    positions = {stamp: i for i, stamp in enumerate(df.index)}
    start_i = positions.get(channel.knowable_at, 0)
    end_i = len(df) - 1
    x0, x1 = df.index[start_i], df.index[end_i]

    for line in (channel.support, channel.resistance):
        fig.add_shape(
            type="line",
            x0=x0, x1=x1,
            y0=line.price_at(start_i), y1=line.price_at(end_i),
            line=dict(color=colour, width=1.6),
            row=row, col=1,
        )

    label = channel.kind.replace("_", " ")
    if channel.bias:
        label += f" ({channel.bias})"
    fig.add_annotation(
        x=x1, y=channel.resistance.price_at(end_i),
        text=f"{label} · {channel.touches} touches",
        showarrow=False, xanchor="left", yanchor="bottom", xshift=6,
        font=dict(size=9, color=colour), row=row, col=1,
    )


def _add_opening_ranges(fig: go.Figure, ranges: list, breaks: list, row: int) -> None:
    """Each session's opening range, and the break of it (lesson 17).

    The range is drawn only across its own session, never projected to the
    right edge: it is a statement about the first 30 minutes of one day, and
    stretching it across the chart would imply it still bounds price on days
    it never applied to.

    A failed break is marked, because the lesson treats it as a signal in its
    own right -- "failed breakouts become powerful reversal signals
    themselves" -- and because a chart that showed only the break would be
    showing the half that, measured here, fails about two-thirds of the time.
    """
    by_date = {b.date: b for b in breaks or []}

    for opening in ranges or []:
        brk = by_date.get(opening.date)
        # The band spans the session the range belongs to, which ends at the
        # break bar or, failing that, at the range itself.
        x1 = brk.break_at if brk is not None else opening.formed_at
        fig.add_shape(
            type="rect",
            x0=opening.formed_at, x1=x1,
            y0=opening.low, y1=opening.high,
            fillcolor=_OR_RANGE_COLOR, opacity=0.12,
            line=dict(width=0), layer="below", row=row, col=1,
        )
        if brk is None:
            continue

        color = _SMC_BULLISH_COLOR if brk.direction == "long" else _SMC_BEARISH_COLOR
        fig.add_shape(
            type="line",
            x0=opening.formed_at, x1=brk.break_at,
            y0=brk.level, y1=brk.level,
            line=dict(color=color, width=1.6,
                      dash="solid" if brk.decisive else "dot"),
            row=row, col=1,
        )
        fig.add_annotation(
            x=brk.break_at, y=brk.level,
            text=("ORB" if brk.decisive else "orb") + (" ✗" if brk.failed else ""),
            showarrow=False, yanchor="bottom" if brk.direction == "long" else "top",
            font=dict(size=9, color=color), row=row, col=1,
        )


def _add_wave_entries(fig: go.Figure, entries: list, x1, row: int) -> None:
    """Wave entry zones and their invalidations (Wave Analysis lesson 13).

    Only entries still in play are worth drawing -- an invalidated zone is a
    line through a level the rules already discarded, and a chart full of them
    is the "counts requiring constant relabeling" the lesson warns about. The
    caller passes `wave_entries.live_entries(...)`.

    Each zone starts at `knowable_at`, not at the pivot it is measured from:
    drawing it from the pivot would show a band existing before anyone could
    have computed it, which is the one claim this whole module is built to
    avoid making.
    """
    for entry in entries:
        color = _WAVE_ENTRY_COLORS.get(entry.direction, "#7d6ba8")
        fig.add_shape(
            type="rect",
            x0=entry.knowable_at, x1=x1, y0=entry.zone_low, y1=entry.zone_high,
            fillcolor=color, opacity=0.14,
            line=dict(width=0), layer="below", row=row, col=1,
        )
        # The invalidation, drawn hard -- "the only objective part of the idea".
        fig.add_shape(
            type="line",
            x0=entry.knowable_at, x1=x1,
            y0=entry.invalidation, y1=entry.invalidation,
            line=dict(color=color, width=1.4, dash="dot"),
            row=row, col=1,
        )
        tag = _WAVE_ENTRY_LABELS.get(entry.kind, entry.kind)
        # Confirmed entries are marked: reaching the zone is not the trade.
        if entry.status == "confirmed":
            tag += " ✓"
        fig.add_annotation(
            x=x1, y=(entry.zone_low + entry.zone_high) / 2,
            text=tag, showarrow=False, xanchor="left", yanchor="middle", xshift=104,
            font=dict(size=9, color=color), row=row, col=1,
        )


def _add_volume_nodes(fig: go.Figure, nodes: list, x0, x1, row: int) -> None:
    """HVN and LVN bands (BigBeluga Market Concepts lesson 15).

    Bands rather than lines, and filled rather than outlined, because the
    claim is about a *stretch* of price: an HVN is where trade clustered and
    an LVN is where it did not. Drawn `layer="below"` so candles stay legible
    over them -- these are terrain, not signals.

    LVNs are hatched-light and HVNs solid-dark, because the two say opposite
    things about what price does there ("stalls" against "moves through") and
    a reader must never have to check a legend to tell which is which.
    """
    for node in nodes:
        is_hvn = node.kind == "hvn"
        fig.add_shape(
            type="rect",
            x0=x0, x1=x1, y0=node.low, y1=node.high,
            fillcolor=_HVN_COLOR if is_hvn else _LVN_COLOR,
            # HVNs scale with how heavy they are; LVNs are uniformly faint,
            # since "almost nothing traded here" has no degrees worth drawing.
            opacity=(0.08 + 0.20 * node.peak_frac) if is_hvn else 0.07,
            line=dict(width=0), layer="below", row=row, col=1,
        )
        fig.add_annotation(
            x=x1, y=(node.low + node.high) / 2,
            text=("HVN" if is_hvn else "LVN") + (" ⌾" if getattr(node, "is_poc", False) else ""),
            showarrow=False, xanchor="left", yanchor="middle", xshift=52,
            font=dict(size=9, color=_HVN_COLOR if is_hvn else _LVN_COLOR),
            row=row, col=1,
        )


def _add_key_level_clusters(fig: go.Figure, clusters: list, x0, x1, row: int) -> None:
    """Prices where several independent families of level agree (lesson 16).

    Deliberately loud, and deliberately few. The lesson's own conclusion is a
    cap -- "two or three well-chosen reference levels beat a dozen scattered
    lines every time" -- so the caller passes `top_key_levels`' output, and
    the label carries the *count* of agreeing families rather than a score,
    because that count is the whole claim being made.

    The band spans the union of its members, so it is visibly wider than any
    one of them: the reader is being shown a zone of agreement, not a price.
    """
    for cluster in clusters:
        color = _SMC_BULLISH_COLOR if cluster.side == "low" else (
            _SMC_BEARISH_COLOR if cluster.side == "high" else "#7d6ba8"
        )
        start = max(cluster.known_from, x0) if cluster.known_from is not None else x0
        fig.add_shape(
            type="rect",
            x0=start, x1=x1, y0=cluster.low, y1=cluster.high,
            fillcolor=color, opacity=0.10 + 0.18 * cluster.strength,
            line=dict(width=0), layer="below", row=row, col=1,
        )
        fig.add_shape(
            type="line",
            x0=start, x1=x1, y0=cluster.price, y1=cluster.price,
            line=dict(color=color, width=1.0 + 2.0 * cluster.strength, dash="solid"),
            row=row, col=1,
        )
        fig.add_annotation(
            x=x1, y=cluster.price,
            text=f"{'+'.join(cluster.sources[:3]).upper()} ({cluster.independence})",
            showarrow=False, xanchor="left", yanchor="middle", xshift=80,
            font=dict(size=9, color=color), row=row, col=1,
        )


def _add_sr_map(fig: go.Figure, levels: list[SRLevel], x0, x1, row: int) -> None:
    """The S/R map as a shaded zone plus an anchor line per level.

    A band rather than a line: Lesson 14 names "treating levels as
    razor-thin lines" as one of four common errors, so drawing a bare line
    here would contradict the very source. `add_shape`, not `add_hrect` /
    `add_hline`, for the same reason as `_add_liquidity_levels` -- those
    span the whole x-domain and would draw a level back before it existed.

    Each level starts at its own origin, **clamped to the visible window**.
    A Daily level's first swing routinely predates the left edge of a 15-min
    chart, and an unclamped x0 silently stretches the figure's x-range back
    months, squashing the candles into the right-hand sliver.

    Score drives line width and band opacity; the timeframe drives the dash;
    the role drives colour, so a flipped level takes the colour of the role
    it plays *now*, which is the point of a flip.
    """
    tiers: dict[str, int] = {}
    for level in levels:
        color = _SR_ROLE_COLORS.get(level.role, _SMC_BULLISH_COLOR)
        start = max(level.first_date, x0)
        tiers[level.timeframe] = tiers.get(level.timeframe, 0) + 1

        fig.add_shape(
            type="rect",
            x0=start, x1=x1, y0=level.low, y1=level.high,
            fillcolor=color, opacity=0.06 + 0.14 * level.score,
            line=dict(width=0), layer="below", row=row, col=1,
        )
        fig.add_shape(
            type="line",
            x0=start, x1=x1, y0=level.price, y1=level.price,
            line=dict(
                color=color,
                dash=_SR_TIMEFRAME_DASH.get(level.timeframe, "dot"),
                width=min(1.0 + 2.0 * level.score, 3.0),
            ),
            row=row, col=1,
        )

        text = f"{_SR_TIMEFRAME_TAGS.get(level.timeframe, level.timeframe)}"
        text += " S" if level.role == "support" else " R"
        text += f" x{level.test_count}"
        if level.flipped:
            text += " ⇄"
        if level.absorbed:
            text += " +"
        if level.round_number:
            text += " ⌾"
        fig.add_annotation(
            x=x1, y=level.price, text=text, showarrow=False,
            xanchor="left", yanchor="middle",
            # Further out than `_add_liquidity_levels`' own 28, so the two
            # horizontal-level overlays don't overprint each other when both
            # are enabled -- the pairing most likely to be on at once.
            xshift=60,
            font=dict(color=color, size=9), row=row, col=1,
        )

    if not levels:
        return
    # One legend entry for the whole overlay, naming the hierarchy the lesson
    # is about -- the same trick `_add_wave_count` uses to surface its score.
    # Coarsest first, whatever order the levels happened to be drawn in --
    # the hierarchy is the point, so "4xD / 3x4H" must not come out as
    # "3x4H / 4xD" just because the lowest-priced level was a 4H one.
    order = list(_SR_TIMEFRAME_DASH)
    summary = " / ".join(
        f"{tiers[tf]}\u00d7{_SR_TIMEFRAME_TAGS.get(tf, tf)}"
        for tf in sorted(tiers, key=lambda t: order.index(t) if t in order else len(order))
    )
    fig.add_trace(
        go.Scatter(
            x=[None], y=[None], mode="lines", name=f"S/R Map — {summary}",
            line=dict(color=_SMC_BULLISH_COLOR, width=2),
            hoverinfo="skip", showlegend=True,
        ),
        row=row, col=1,
    )


def _add_smc_equal_highs_lows(fig: go.Figure, levels: list[SmcEqualLevel], row: int) -> None:
    """Dotted line connecting two near-equal same-type pivots, labeled
    EQH/EQL -- a liquidity-pool marker.
    """
    for lvl in levels:
        is_high = lvl.type == "EQH"
        color = _SMC_BEARISH_COLOR if is_high else _SMC_BULLISH_COLOR
        fig.add_shape(
            type="line", x0=lvl.first_date, x1=lvl.second_date, y0=lvl.first_price, y1=lvl.second_price,
            line=dict(color=color, dash="dot", width=1), row=row, col=1,
        )
        fig.add_annotation(
            x=lvl.second_date, y=lvl.second_price, text=lvl.type, showarrow=False,
            xanchor="left", yanchor="bottom" if is_high else "top",
            yshift=_LABEL_CLEARANCE_PX if is_high else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=9), row=row, col=1,
        )


def _add_smc_fair_value_gaps(fig: go.Figure, gaps: list[SmcFairValueGap], row: int) -> None:
    for gap in gaps:
        color = _SMC_FVG_COLORS[gap.bias]
        fig.add_shape(
            type="rect", x0=gap.start_date, x1=gap.end_date, y0=gap.bottom, y1=gap.top,
            fillcolor=color, opacity=0.12 if gap.filled else 0.30, line_width=0, layer="below", row=row, col=1,
        )


_SMC_MTF_LABELS = {"D": ("PDH", "PDL"), "W": ("PWH", "PWL"), "M": ("PMH", "PML")}
_SMC_MTF_COLOR = "#2157f3"


def _add_smc_mtf_levels(fig: go.Figure, levels: dict[str, SmcPriorPeriodLevel], x1, row: int) -> None:
    """Prior fully-completed Day/Week/Month high/low, projected forward --
    "PDH/PDL" etc. per the source script's own labels.
    """
    for period, level in levels.items():
        high_label, low_label = _SMC_MTF_LABELS[period]
        for y, text in ((level.high, high_label), (level.low, low_label)):
            fig.add_shape(
                type="line", x0=level.period_end, x1=x1, y0=y, y1=y,
                line=dict(color=_SMC_MTF_COLOR, dash="solid", width=1), row=row, col=1,
            )
            fig.add_annotation(
                x=x1, y=y, text=text, showarrow=False, xanchor="left", yanchor="middle",
                font=dict(color=_SMC_MTF_COLOR, size=9), row=row, col=1,
            )


def _add_smc_strong_weak(
    fig: go.Figure, top: SmcStrongWeakLevel | None, bottom: SmcStrongWeakLevel | None, x1, row: int,
) -> None:
    for level in (top, bottom):
        if level is None:
            continue
        is_high = level.type == "H"
        color = _SMC_BEARISH_COLOR if is_high else _SMC_BULLISH_COLOR
        fig.add_shape(
            type="line", x0=level.date, x1=x1, y0=level.price, y1=level.price,
            line=dict(color=color, dash="solid", width=1), row=row, col=1,
        )
        fig.add_annotation(
            x=x1, y=level.price, text=level.label, showarrow=False,
            xanchor="left", yanchor="bottom" if is_high else "top",
            yshift=_LABEL_CLEARANCE_PX if is_high else -_LABEL_CLEARANCE_PX,
            font=dict(color=color, size=9), row=row, col=1,
        )


def _add_smc_premium_discount_zones(fig: go.Figure, zones: list[SmcZone], x1, row: int) -> None:
    """Premium/Discount/Equilibrium *thin bands* -- see
    `core.smc_luxalgo.compute_premium_discount_zones` for why these are
    much narrower than `_add_pd_zone`'s classic 50/50 split.
    """
    for zone in zones:
        color = _SMC_ZONE_COLORS[zone.kind]
        fig.add_shape(
            type="rect", x0=zone.start_date, x1=x1, y0=zone.bottom, y1=zone.top,
            fillcolor=color, opacity=0.20, line_width=0, layer="below", row=row, col=1,
        )
        fig.add_annotation(
            x=zone.start_date + (x1 - zone.start_date) / 2, y=zone.label_price, text=zone.kind.capitalize(),
            showarrow=False, xanchor="center", yanchor="middle",
            font=dict(color=color, size=10), row=row, col=1,
        )


def _add_pd_zone(fig: go.Figure, dealing_range: DealingRange, x0, x1, row: int, eq_band_frac: float = 0.06) -> None:
    """Premium (red, upper half of the dealing range) / Discount (blue,
    lower half) / Equilibrium (gray band, not just a line) zones, labeled
    center-of-band rather than right-edge-anchored -- matches the reference
    SMC-style chart's solid, centrally-labeled band convention.
    """
    high, low, eq = dealing_range.high, dealing_range.low, dealing_range.equilibrium
    span = high - low
    eq_half_band = (span * eq_band_frac / 2) if span > 0 else 0.0
    eq_top, eq_bottom = eq + eq_half_band, eq - eq_half_band

    fig.add_shape(
        type="rect", x0=x0, x1=x1, y0=eq_top, y1=high,
        fillcolor="#e35d6a", opacity=0.12, line_width=0, layer="below", row=row, col=1,
    )
    fig.add_shape(
        type="rect", x0=x0, x1=x1, y0=low, y1=eq_bottom,
        fillcolor="#4a90d9", opacity=0.12, line_width=0, layer="below", row=row, col=1,
    )
    fig.add_shape(
        type="rect", x0=x0, x1=x1, y0=eq_bottom, y1=eq_top,
        fillcolor="#9e9e9e", opacity=0.20, line_width=0, layer="below", row=row, col=1,
    )

    x_center = x0 + (x1 - x0) / 2
    for y, text, color in (
        ((high + eq_top) / 2, "Premium", "#c0392b"),
        ((low + eq_bottom) / 2, "Discount", "#2e6da4"),
        (eq, "Equilibrium", "#666666"),
    ):
        fig.add_annotation(
            x=x_center, y=y, text=text, showarrow=False, xanchor="center", yanchor="middle",
            font=dict(color=color, size=11), row=row, col=1,
        )


def _add_weekly_high_low(fig: go.Figure, weekly_high_low, x1, row: int) -> None:
    """Previous Week High/Low (PWH/PWL): horizontal reference lines from the
    end of that completed week to the chart's right edge, labeled there.
    """
    for y, text in ((weekly_high_low.high, "PWH"), (weekly_high_low.low, "PWL")):
        fig.add_shape(
            type="line", x0=weekly_high_low.week_end, x1=x1, y0=y, y1=y,
            line=dict(color="#3366cc", dash="solid", width=1.2), row=row, col=1,
        )
        fig.add_annotation(
            x=x1, y=y, text=text, showarrow=False, xanchor="left", yanchor="middle",
            font=dict(color="#3366cc", size=10), row=row, col=1,
        )


def _add_fvgs(fig: go.Figure, fvgs: list[FairValueGap], row: int) -> None:
    for gap in fvgs:
        color = "green" if gap.type == "bullish" else "red"
        fig.add_shape(
            type="rect", x0=gap.start_date, x1=gap.end_date, y0=gap.bottom, y1=gap.top,
            fillcolor=color, opacity=0.10 if gap.filled else 0.22, line_width=0, layer="below",
            row=row, col=1,
        )


_ZONE_STRENGTH_OPACITY = {"weak": 0.10, "balanced": 0.18, "high": 0.28, "strong": 0.40}


def _add_pd_array_zones(fig: go.Figure, zones: list[PDArrayZone], kind: str, row: int) -> None:
    """Generic renderer for any non-FVG `core.pd_array` zone kind (Order
    Blocks, Breaker Blocks, Mitigation Blocks, Unicorn, OB+FVG Confluence,
    NDOG, NWOG, Volume-Weighted Order Block) -- the Plotly counterpart of
    `pd_array.py`'s own matplotlib-side `plot_zones_on_axis`, sharing its
    `ZONE_STYLES` dict so box colors match between the two renderers.

    Zones carrying a `strength` tier (Order Blocks, Breaker Blocks -- see
    `pd_array.classify_zone_strength`) are drawn more or less opaque by
    tier, matching the lesson's "a small Strong zone can be far more
    meaningful than a large Weak one" -- size on the chart is unaffected,
    only visual weight. Zone kinds without a strength tier fall back to the
    previous flat opacity.
    """
    style = ZONE_STYLES[kind]
    dash = _MPL_TO_PLOTLY_DASH.get(style["linestyle"], "solid")
    for z in zones:
        color = style[z.type]
        base_opacity = _ZONE_STRENGTH_OPACITY.get(getattr(z, "strength", None), 0.18)
        opacity = base_opacity * (0.5 if z.filled else 1.0)
        fig.add_shape(
            type="rect", x0=z.start_date, x1=z.end_date, y0=z.bottom, y1=z.top,
            fillcolor=color, opacity=opacity,
            line=dict(color=color, dash=dash, width=1.0), layer="below",
            row=row, col=1,
        )


def _add_trade_levels(fig: go.Figure, levels: list, row: int) -> None:
    """Render `vp_playbook` `TradeLevel`s as horizontal dashed lines labeled
    by `setup_kind` (+ confluences, if any) -- the Plotly counterpart of
    `scanning.charts.plot_levels_on_axis`.
    """
    for level in levels:
        color = _LEVEL_DIRECTION_COLORS.get(level.direction, "#666666")
        label = level.setup_kind + (f" ({'+'.join(level.confluences)})" if level.confluences else "")
        fig.add_hline(
            y=level.price, line=dict(color=color, dash="dash", width=1.0),
            annotation_text=label, annotation_position="right",
            annotation_font=dict(size=9, color=color), row=row, col=1,
        )


# BigBeluga's Session VWAP Profile & Candle Delta -- see
# `core.vwap_band_profile`. Blue when the VWAP is rising, red when falling,
# matching the script's default palette.
_VWAP_BAND_RISING = "#2962ff"
_VWAP_BAND_FALLING = "#e91e63"
_VWAP_BAND_EDGE = "#8a8f98"


def _vwap_band_segments(dates, values, groups) -> tuple[list, list]:
    """(x, y) for a per-anchor-period line, with a NaN between periods.

    Same mechanism as `_xy_with_session_breaks`, but keyed on the anchor
    period changing rather than on the calendar day. The two are not
    interchangeable here: this indicator's anchor is seven months on daily
    bars and 2-4 days on intraday ones, so breaking on the day would carve
    an intraday line into fragments and would miss every real boundary on a
    daily chart. That is also why these columns are deliberately *not*
    registered in `_OVERLAY_RESETS_EACH_SESSION`.
    """
    xs: list = []
    ys: list = []
    previous = None
    for date, value, group in zip(dates, values, groups):
        if previous is not None and group != previous:
            xs.append(date)
            ys.append(float("nan"))
        xs.append(date)
        ys.append(value)
        previous = group
    return xs, ys


def _add_vwap_band_profile(
    fig: go.Figure, result, row: int, *,
    max_profile_periods: int = 4, label_periods: int = 2, label_top_bins: int = 12,
) -> None:
    """VWAP bands, the per-period band-bounded profile, POC and signals.

    **Only the most recent `max_profile_periods` periods get a profile.**
    This is Pine's `maxSessions` input (default 3) and it is not merely
    object-limit bookkeeping: on 15-minute bars the script's own anchor is
    two days, so 55 days of data is 158 periods and drawing every one would
    emit ~7,900 rectangles. Each is a `fig.add_shape` call that revalidates
    the layout, which took the chart request past ten minutes before this cap
    existed. The bands and signals still span the whole chart -- they are two
    line traces and cost nothing.

    The bin labels are capped for the same reason and one more: with
    `auto_bin_count` the script allows 250 bins, so even four periods would
    put 1,000 annotations into a figure serialised to JSON on every request.
    Only the most recent `label_periods` periods get labels, and only their
    `label_top_bins` heaviest bins -- which is where a reader looks anyway.
    """
    dates = list(result.vwap.index)
    groups = list(result.group)

    # Bands first, so the profile and markers sit over them.
    for column, colour in ((result.upper, _VWAP_BAND_EDGE), (result.lower, _VWAP_BAND_EDGE)):
        xs, ys = _vwap_band_segments(dates, list(column), groups)
        fig.add_trace(
            go.Scatter(
                x=xs, y=ys, mode="lines", name="VWAP band",
                line=dict(color=colour, width=1, dash="dot"),
                showlegend=False, hoverinfo="skip",
            ),
            row=row, col=1,
        )

    # The VWAP itself, split into rising and falling runs so the slope shows.
    # No fill between the bands: `_OVERLAY_DASH`'s comment above records that
    # Plotly draws a spurious diagonal once `_apply_rangebreaks` is applied.
    rising = list(result.rising)
    for is_rising, colour, name in (
        (True, _VWAP_BAND_RISING, "VWAP (rising)"),
        (False, _VWAP_BAND_FALLING, "VWAP (falling)"),
    ):
        masked = [
            value if up == is_rising else float("nan")
            for value, up in zip(result.vwap, rising)
        ]
        xs, ys = _vwap_band_segments(dates, masked, groups)
        fig.add_trace(
            go.Scatter(
                x=xs, y=ys, mode="lines", name=name,
                line=dict(color=colour, width=2), connectgaps=False,
            ),
            row=row, col=1,
        )

    labelled = {p.start for p in result.periods[-label_periods:]} if label_periods else set()
    drawn = result.periods[-max_profile_periods:] if max_profile_periods else result.periods
    for period in drawn:
        if not period.bins:
            continue
        _add_embedded_volume_profile(fig, period, period.start, period.end, row=row)

        if period.poc_price is not None:
            # A shape bounded by the period, never `add_hline`: this POC was
            # computed from these bars and applies to no others, and an hline
            # would run it across every period on the chart.
            fig.add_shape(
                type="line", x0=period.start, x1=period.end,
                y0=period.poc_price, y1=period.poc_price,
                line=dict(color="#b8860b", width=2, dash="dash" if period.complete else "dot"),
                row=row, col=1,
            )

        if period.start not in labelled:
            continue
        # Heaviest first, but skip any bin too close to one already labelled.
        # A 50-bin profile over a 60-point range puts bins ~1.2 points apart,
        # which at any normal zoom is a few pixels -- without this the labels
        # stack into an illegible column instead of annotating anything.
        min_gap = (period.upper - period.lower) / 18.0
        placed: list[float] = []
        for b in sorted(period.bins, key=lambda x: x.volume, reverse=True):
            if len(placed) >= label_top_bins:
                break
            if b.bull_count == 0 and b.bear_count == 0:
                continue
            mid = (b.low + b.high) / 2.0
            if any(abs(mid - y) < min_gap for y in placed):
                continue
            placed.append(mid)
            fig.add_annotation(
                x=period.end, y=mid,
                text=f"[+{b.bull_count} | -{b.bear_count}]",
                showarrow=False, xanchor="left", xshift=6,
                font=dict(size=8, color="#99a1bd"), row=row, col=1,
            )

    for side, symbol, colour, anchor_col in (
        ("upper", "triangle-down", _SMC_BEARISH_COLOR, "high"),
        ("lower", "triangle-up", _SMC_BULLISH_COLOR, "low"),
    ):
        picked = [s for s in result.signals if s.side == side]
        if not picked:
            continue
        fig.add_trace(
            go.Scatter(
                x=[s.date for s in picked], y=[s.price for s in picked],
                mode="markers", name=f"{side} reversal",
                marker=dict(symbol=symbol, size=9, color=colour),
                hovertext=[f"failed probe of the {side} band" for _ in picked],
            ),
            row=row, col=1,
        )


def _add_corporate_actions(fig: go.Figure, actions: list, df: pd.DataFrame, row: int) -> None:
    """Ex-dividend dates and splits as markers under the price.

    Drawn at the bar's own low rather than at any price the corporate-action
    feed reports. The charts here are forward-adjusted (`autype="QFQ"`) while
    the feed's reference prices are not, so a price from that feed would sit
    at the wrong level by exactly the adjustment -- and would look plausible
    doing it. Only the date is common to both.

    A split is marked distinctly from a dividend: one changes the share count
    and the whole prior series, the other is a cash event.
    """
    if not actions or df.empty:
        return

    first, last = df.index[0], df.index[-1]
    for kind, symbol, colour in (
        ("dividend", "triangle-up-open", "#4682b4"),
        ("split", "star-open", "#b8860b"),
    ):
        picked = []
        for a in actions:
            if a.get("kind") != kind:
                continue
            when = pd.Timestamp(a["date"])
            if when < first or when > last:
                continue
            # The feed's date may be a non-trading day; anchor to the first
            # bar at or after it so the marker lands on the series.
            nearest = df.index[df.index >= when]
            if len(nearest):
                picked.append((nearest[0], a["detail"]))
        if not picked:
            continue
        fig.add_trace(
            go.Scatter(
                x=[p[0] for p in picked],
                y=[df.loc[p[0], "low"] for p in picked],
                mode="markers", name=kind,
                marker=dict(symbol=symbol, size=10, color=colour,
                            line=dict(width=1.4, color=colour)),
                hovertext=[p[1] for p in picked], hoverinfo="text+x",
            ),
            row=row, col=1,
        )


def _add_volume_profile(fig: go.Figure, profile, df_index, row: int, max_width_frac: float = 0.15) -> None:
    """Render a `core.volume_profile.VolumeProfile` as a horizontal bin
    histogram hugging the right edge of the visible date range (bar width
    proportional to bin volume, relative to the heaviest bin) plus
    POC/VAH/VAL lines. No existing Plotly rendering of `VolumeProfile` to
    port from -- `volume_profile.py`'s own `plot_volume_profile_on_axis` is
    matplotlib-only; this is a new visual convention for the Plotly chart,
    not a port of that function.
    """
    if not profile.bins:
        return

    max_vol = max(b.volume for b in profile.bins) or 1.0
    total_span = df_index[-1] - df_index[0]
    right_edge = df_index[-1]

    for b in profile.bins:
        if b.volume <= 0:
            continue
        width_frac = (b.volume / max_vol) * max_width_frac
        fig.add_shape(
            type="rect", x0=right_edge - total_span * width_frac, x1=right_edge, y0=b.low, y1=b.high,
            fillcolor="#4682b4", opacity=0.35, line_width=0, layer="below", row=row, col=1,
        )

    for y, text, color in (
        (profile.poc_price, "POC", "#b8860b"),
        (profile.vah, "VAH", "#4682b4"),
        (profile.val, "VAL", "#4682b4"),
    ):
        fig.add_hline(
            y=y, line=dict(color=color, dash="dot", width=1.2),
            annotation_text=text, annotation_position="left", row=row, col=1,
        )


def _add_embedded_volume_profile(fig: go.Figure, profile, x0, x1, row: int, max_width_frac: float = 0.6) -> None:
    """Render a Volume Profile as a bin histogram anchored *inside* a given
    setup window's own bounding box (`x0`-`x1`) rather than hugging the
    chart's right edge like `_add_volume_profile` -- shows an order-block-
    style setup's internal volume distribution.

    This is a best-effort interpretation of an ambiguous element in a
    reference screenshot (a striped box inside a setup window) that wasn't
    precisely identifiable -- not a guaranteed exact visual match.
    """
    if not profile.bins:
        return
    max_vol = max(b.volume for b in profile.bins) or 1.0
    span = x1 - x0

    for b in profile.bins:
        if b.volume <= 0:
            continue
        width_frac = (b.volume / max_vol) * max_width_frac
        fig.add_shape(
            type="rect", x0=x0, x1=x0 + span * width_frac, y0=b.low, y1=b.high,
            fillcolor="#4682b4", opacity=0.4, line=dict(color="#2c5f8a", width=0.5),
            layer="below", row=row, col=1,
        )


def apply_crosshair(fig: go.Figure) -> None:
    """Horizontal half of the crosshair: a spike line on whichever panel
    the cursor is over, spanning that panel's own width. `spikesnap
    ="cursor"` tracks the mouse continuously rather than jumping between
    data points, so it reads as a real crosshair rather than a highlighted
    bar.

    The vertical half is deliberately NOT done here: Plotly's own x-axis
    spike (even with `spikemode="across"`) is confined to the one subplot
    row it belongs to, not the other stacked panels -- `matches`-linking
    the x-axes (from `shared_xaxes=True`) only synchronizes pan/zoom, not
    hover/spike rendering across rows. A vertical line that actually spans
    every stacked subchart needs a `yref="paper"` shape redrawn on each
    hover event, which only the frontend can do (see `ChartView.tsx`'s
    `onHover`/`onUnhover`) -- so every figure this builds is deliberately
    left with no vertical spike of its own for the frontend to add one
    uniformly, single-panel or multi-panel alike.
    """
    fig.update_yaxes(
        showspikes=True, spikemode="across", spikesnap="cursor",
        spikecolor="rgba(120, 120, 120, 0.6)", spikethickness=1, spikedash="solid",
    )


def _apply_rangebreaks(fig: go.Figure, df: pd.DataFrame) -> None:
    """Hide weekends (every market this repo charts -- US, ASX -- is closed
    Sat/Sun) and, for intraday bars, the overnight gap between one session's
    close and the next session's open. Without this, Plotly's date/time axis
    allocates x-axis space proportional to real calendar time, so non-trading
    hours show up as a long flat stretch instead of being compressed away.

    Session hours are read off the fetched data itself (the min/max bar time
    actually seen) rather than hardcoded to one market's hours, since this
    repo routes NASDAQ and ASX symbols (different sessions) through the same
    chart-building code.
    """
    if df.empty:
        return

    breaks: list[dict] = [dict(bounds=["sat", "mon"])]

    distinct_times = set(df.index.time)
    if len(distinct_times) > 1:  # intraday bars -- daily bars share one fixed time
        session_start = min(distinct_times)
        session_end = max(distinct_times)
        start_hour = session_start.hour + session_start.minute / 60
        end_hour = session_end.hour + session_end.minute / 60

        # The break must start when the last bar's period *ends*, not when it
        # begins. A bar stamped 16:00 covers 16:00 onward, so a break at 16.0
        # swallows it: Plotly collapses it onto the boundary and it overlaps
        # the bar before it. Barely visible at 15min, glaring on a 4h US
        # chart where the session is only two bars wide.
        within_day = df.index.to_series().groupby(df.index.normalize()).diff().dropna()
        bar_hours = within_day.median().total_seconds() / 3600 if not within_day.empty else 0.0
        end_hour = (end_hour + bar_hours) % 24

        # Equal bounds would hide the whole axis rather than nothing, which is
        # what a session spanning the full 24h resolves to.
        if start_hour != end_hour:
            breaks.append(dict(bounds=[end_hour, start_hour], pattern="hour"))

    fig.update_xaxes(rangebreaks=breaks)


def _add_volume(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """Per-bar traded Volume, colored by that bar's own candle direction.

    `stepped` is accepted (not used) only for a uniform renderer signature
    with the line-based sub-charts -- a Bar trace has no line shape to set.
    """
    colors = ["#26a69a" if c >= o else "#ef5350" for o, c in zip(df["open"], df["close"])]
    fig.add_trace(
        go.Bar(x=df.index, y=df["volume"], marker_color=colors, name="Volume", showlegend=False),
        row=row, col=1,
    )


def _add_rsi(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    xs, ys = _line_xy_with_session_breaks(df, "rsi14")
    fig.add_trace(
        go.Scatter(
            x=xs, y=ys, mode="lines", name="RSI(14)",
            line=dict(color="#7f7f7f", shape="hv" if stepped else "linear"),
        ),
        row=row, col=1,
    )
    fig.add_hline(y=70, line=dict(color="red", dash="dot", width=1), row=row, col=1)
    fig.add_hline(y=30, line=dict(color="green", dash="dot", width=1), row=row, col=1)
    fig.update_yaxes(range=[0, 100], row=row, col=1)


def _add_macd(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """MACD sub-panel: histogram (macd - signal) plus the MACD and signal
    lines -- same three `core.indicators.macd` columns (`macd`, `macd_signal`,
    `macd_hist`) and color convention as analyze.py's matplotlib version.
    """
    # Histogram bars don't connect to their neighbors, so they don't need
    # the session-break treatment -- only the MACD/Signal lines do.
    hist_colors = ["#26a69a" if v >= 0 else "#ef5350" for v in df["macd_hist"]]
    fig.add_trace(
        go.Bar(x=df.index, y=df["macd_hist"], marker_color=hist_colors, name="MACD Hist", showlegend=False),
        row=row, col=1,
    )
    macd_xs, macd_ys = _line_xy_with_session_breaks(df, "macd")
    fig.add_trace(
        go.Scatter(
            x=macd_xs, y=macd_ys, mode="lines", name="MACD",
            line=dict(color="#1f77b4", width=1.2, shape="hv" if stepped else "linear"),
        ),
        row=row, col=1,
    )
    signal_xs, signal_ys = _line_xy_with_session_breaks(df, "macd_signal")
    fig.add_trace(
        go.Scatter(
            x=signal_xs, y=signal_ys, mode="lines", name="Signal",
            line=dict(color="#ff7f0e", width=1.2, shape="hv" if stepped else "linear"),
        ),
        row=row, col=1,
    )
    fig.add_hline(y=0, line=dict(color="gray", dash="dot", width=1), row=row, col=1)


def _add_volume_delta_panel(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """Per-bar Volume Delta (`core.indicators.volume_delta`) as a bar
    histogram, green above zero (net buying) / red below (net selling).

    `stepped` is accepted (not used) only for a uniform renderer signature
    with the line-based sub-charts -- a Bar trace has no line shape to set.
    """
    colors = ["#26a69a" if v >= 0 else "#ef5350" for v in df["volume_delta"]]
    fig.add_trace(
        go.Bar(x=df.index, y=df["volume_delta"], marker_color=colors, name="Volume Delta", showlegend=False),
        row=row, col=1,
    )
    fig.add_hline(y=0, line=dict(color="gray", dash="dot", width=1), row=row, col=1)


def _add_capital_flow_panel(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """Net capital flow per day, split into institutional and retail.

    Two series rather than one net number, because the whole value of this
    dataset is the two disagreeing. A day of net inflow driven entirely by
    the small bucket while the super and big buckets sell is retail buying
    what institutions are distributing, and a single bar cannot show it.

    `main_in_flow` is the gateway's own super+big aggregate -- the
    institutional side -- drawn as bars. `sml_in_flow` is the retail side,
    drawn as a line over them so the divergence reads at a glance rather
    than having to be reconstructed from two bar colours.

    `stepped` is accepted, not used, for a uniform renderer signature.
    """
    if "capital_flow_main" not in df.columns:
        return

    main = df["capital_flow_main"]
    colors = ["#26a69a" if (v is not None and v >= 0) else "#ef5350" for v in main]
    fig.add_trace(
        go.Bar(x=df.index, y=main, marker_color=colors, name="Institutional flow",
               showlegend=False, hovertemplate="institutional %{y:,.0f}<extra></extra>"),
        row=row, col=1,
    )
    if "capital_flow_small" in df.columns:
        fig.add_trace(
            go.Scatter(x=df.index, y=df["capital_flow_small"], mode="lines",
                       name="Retail flow", line=dict(color="#b8860b", width=1.2),
                       hovertemplate="retail %{y:,.0f}<extra></extra>"),
            row=row, col=1,
        )
    fig.add_hline(y=0, line=dict(color="gray", dash="dot", width=1), row=row, col=1)


def _add_cvd_panel(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """Cumulative Volume Delta (`core.indicators.cumulative_volume_delta`)
    as a line.

    Deliberately a line, not the bar histogram Volume Delta uses above it.
    CVD is a *running total*, so what carries meaning is its slope and its
    divergence from price -- whether it grinds up while price stalls, say.
    Drawn as bars from zero, every bar simply restates the same accumulated
    figure, which reads as a solid block drifting off one edge of the panel
    and says nothing per-bar.

    Single-colored for the same reason: green/red-by-sign is right for
    per-bar delta, but a cumulative total's sign only reflects where the
    loaded window happens to start, so coloring by it implies a bullish or
    bearish reading that isn't there. The zero line stays as the reference
    for where the window began.

    `stepped` gets the same treatment as the other line panels -- see
    `_add_rsi` -- flattening each higher-timeframe bar when the series was
    computed on a coarser interval than the chart's own.
    """
    xs, ys = _line_xy_with_session_breaks(df, "cvd")
    fig.add_trace(
        go.Scatter(
            x=xs, y=ys, mode="lines", name="CVD", showlegend=False,
            line=dict(width=1.4, color="#7e57c2", shape="hv" if stepped else "linear"),
        ),
        row=row, col=1,
    )
    fig.add_hline(y=0, line=dict(color="gray", dash="dot", width=1), row=row, col=1)


# Bottom sub-chart panels, keyed by the id a caller passes in `subcharts`.
# Each renderer trusts its required column(s) already exist on `df` -- the
# caller (chart_service.py) only includes an id here once it has computed
# the backing column(s) successfully, same "compute first, render whatever
# exists" split as the SMA/EMA/VWAP overlays and the original RSI panel.
# Divergence between price and an oscillator (see core.divergence). Bullish
# and bearish take the same direction pair as every other overlay; regular
# draws solid and hidden dashed, because they argue opposite things and a
# reader glancing at the chart must not have to check a legend to tell which.
_DIVERGENCE_COLORS = {"bullish": _LEVEL_DIRECTION_COLORS["long"], "bearish": _LEVEL_DIRECTION_COLORS["short"]}


def _add_divergences(fig: go.Figure, divergences: list, row: int, *, osc_row: int | None = None) -> None:
    """Divergences as a line across the two pivots, on price and on the panel.

    **Two traces, not one.** A single line spanning both panels is not
    possible here: Plotly confines a row's shapes to that row, and
    `shared_xaxes` synchronises pan and zoom but not rendering -- the same
    limit `apply_crosshair` documents for the vertical spike. So the price
    leg and the oscillator leg are drawn separately with matching colour and
    dash, and the eye pairs them by their shared x-coordinates.

    `osc_row` is None when that oscillator's panel is not on screen, which is
    a normal state -- someone can enable the divergence overlay without the
    RSI panel. The price leg alone is still worth drawing.
    """
    for kind in ("regular", "hidden"):
        for direction in ("bullish", "bearish"):
            group = [d for d in divergences if d.kind == kind and d.direction == direction]
            if not group:
                continue
            color = _DIVERGENCE_COLORS[direction]
            dash = "solid" if kind == "regular" else "dash"
            name = divergences[0].oscillator.upper()

            for label, ys, target in (
                ("", [(d.prior_price, d.recent_price) for d in group], row),
                ("", [(d.prior_value, d.recent_value) for d in group], osc_row),
            ):
                if target is None:
                    continue
                xs_all, ys_all = [], []
                for d, (y0, y1) in zip(group, ys):
                    # None between segments keeps them separate strokes in one
                    # trace, rather than one polyline zig-zagging between
                    # unrelated pivot pairs.
                    xs_all += [d.prior_date, d.recent_date, None]
                    ys_all += [y0, y1, None]
                fig.add_trace(
                    go.Scatter(
                        x=xs_all, y=ys_all, mode="lines+markers",
                        line=dict(color=color, width=1.6, dash=dash),
                        marker=dict(size=6, color=color),
                        name=f"{name} {kind} {direction}",
                        legendgroup=f"div-{name}-{kind}-{direction}",
                        showlegend=target == row,
                        hovertemplate=f"{name} {kind} {direction}<extra></extra>",
                    ),
                    row=target, col=1,
                )


# Which subchart panel carries each oscillator, when one is on screen. Stoch,
# MFI and OBV have no panel of their own yet, so their divergences draw the
# price leg only -- which is the majority of the information anyway.
_DIVERGENCE_PANELS = {"rsi": "rsi", "macd": "macd", "cvd": "cvd"}

def _add_nwo(fig: go.Figure, df: pd.DataFrame, row: int, *, stepped: bool = False) -> None:
    """The Neural Weight Oscillator panel (Zeiierman, ported in core).

    The signal dots are drawn on the panel rather than the price chart because
    that is where their condition lives -- the dot means "the line crossed its
    signal inside an extreme zone", and putting it on price would invite
    reading it as a price level.

    The zone lines at 30 and 70 are drawn solid rather than dotted, unlike the
    20/80 extremes: 30 and 70 are not decoration here, they are a *gate* the
    signal actually requires, and a reader should be able to see why a dot did
    or did not fire.
    """
    shape = "hv" if stepped else "linear"

    xs, ys = _line_xy_with_session_breaks(df, "nwo")
    fig.add_trace(
        go.Scatter(x=xs, y=ys, mode="lines", name="NWO",
                   line=dict(color="#00e5ff", width=2, shape=shape)),
        row=row, col=1,
    )
    xs, ys = _line_xy_with_session_breaks(df, "nwo_signal")
    fig.add_trace(
        go.Scatter(x=xs, y=ys, mode="lines", name="NWO signal",
                   line=dict(color="#c8c8c8", width=1, shape=shape)),
        row=row, col=1,
    )

    if "nwo_hist" in df.columns:
        hist = df["nwo_hist"]
        # Bars need no session-break treatment -- a gap is simply a missing bar.
        fig.add_trace(
            go.Bar(x=df.index, y=hist + 50.0, base=50.0, name="NWO histogram",
                   marker_color=["#00e5ff" if v >= 0 else "#ff2d75" for v in hist.fillna(0)],
                   opacity=0.45),
            row=row, col=1,
        )

    for level, dash in ((80, "dot"), (70, "solid"), (50, "dash"), (30, "solid"), (20, "dot")):
        colour = "#7c8ea3" if level == 50 else ("#00ffcc" if level > 50 else "#ed3a58")
        fig.add_hline(y=level, line=dict(color=colour, dash=dash, width=1), row=row, col=1)

    for col, colour, name in (("nwo_bull", "#00e5ff", "NWO bull"), ("nwo_bear", "#ff2d75", "NWO bear")):
        if col not in df.columns:
            continue
        hits = df.index[df[col].fillna(False).astype(bool)]
        if len(hits) == 0:
            continue
        fig.add_trace(
            go.Scatter(x=hits, y=df.loc[hits, "nwo"], mode="markers", name=name,
                       marker=dict(color=colour, size=9, symbol="circle",
                                   line=dict(color="#ffffff", width=1))),
            row=row, col=1,
        )

    fig.update_yaxes(range=[0, 100], row=row, col=1)


_SUBCHART_RENDERERS = {
    "volume": _add_volume,
    "rsi": _add_rsi,
    "macd": _add_macd,
    "volume_delta": _add_volume_delta_panel,
    "capital_flow": _add_capital_flow_panel,
    "cvd": _add_cvd_panel,
    "nwo": _add_nwo,
}


def build_interactive_chart(
    code: str,
    df: pd.DataFrame,
    swings: list[SwingPoint] | None = None,
    events: list[StructureEvent] | None = None,
    dealing_range: DealingRange | None = None,
    fvgs: list[FairValueGap] | None = None,
    zones: dict[str, list[PDArrayZone]] | None = None,
    trade_levels: list | None = None,
    volume_profile=None,
    weekly_high_low=None,
    swing_strengths: list | None = None,
    structural_protection: list[str] | None = None,
    swing_failure_patterns: list[SwingFailurePattern] | None = None,
    sfp_liquidity_combos: list | None = None,
    divergences: dict | None = None,
    entry_markers: list[tuple] | None = None,
    embedded_volume_profiles: list[tuple] | None = None,
    trend_matrix: TrendMatrixResult | None = None,
    trend_matrix_show_stop: bool = True,
    trend_projection: LinearTrendResult | None = None,
    swing_trendlines: list[SwingTrendline] | None = None,
    candlestick_patterns: list[PatternResult] | None = None,
    trades: list[TradeMarker] | None = None,
    liquidity_levels: list[LiquidityLevel] | None = None,
    sr_levels: list[SRLevel] | None = None,
    volume_nodes: list | None = None,
    key_level_clusters: list | None = None,
    wave_entries: list | None = None,
    opening_ranges: list | None = None,
    opening_range_breaks: list | None = None,
    vwap_band_profile=None,
    corporate_actions=None,
    channel=None,
    wave_count: WaveCount | None = None,
    smc_internal_structure: list[SmcEvent] | None = None,
    smc_swing_structure: list[SmcEvent] | None = None,
    smc_internal_order_blocks: list[SmcOrderBlock] | None = None,
    smc_swing_order_blocks: list[SmcOrderBlock] | None = None,
    smc_equal_highs_lows: list[SmcEqualLevel] | None = None,
    smc_fair_value_gaps: list[SmcFairValueGap] | None = None,
    smc_mtf_levels: dict[str, SmcPriorPeriodLevel] | None = None,
    smc_strong_weak: tuple | None = None,
    smc_premium_discount_zones: list[SmcZone] | None = None,
    subcharts: list[str] | None = None,
    subcharts_stepped: bool = False,
    title: str | None = None,
) -> go.Figure:
    """Build an interactive candlestick chart: price (+ any of sma10/sma30/
    sma60/sma180/ema10/ema30/ema60/ema180/vwap/vwap_upper/vwap_lower/avwap/
    bb_mid/bb_upper/bb_lower already present as columns on `df` -- see
    `_OVERLAY_COLORS`), volume, and zero or more bottom sub-chart panels
    (RSI, MACD, Volume Delta,
    Cumulative Volume Delta, ...), with the same market structure (swings/
    BOS/ChoCH), premium/discount zone, and Fair Value Gap annotations as
    analyze.py's static charts. Hover for OHLCV, drag to zoom, double-click
    to reset, click legend entries to toggle traces.

    Args:
        zones: additional `core.pd_array` zone kinds beyond FVG, keyed by
            their `kind` string (e.g. `{"ob": [...], "vwob": [...]}`) -- see
            `pd_array.ZONE_STYLES` for every recognized kind.
        trade_levels: `vp_playbook` `TradeLevel`s (e.g. from
            `strategies.registry.SETUP_REGISTRY[...].detect_fn`), drawn as
            horizontal dashed lines labeled by `setup_kind` -- the same
            convention as `scanning.charts.plot_levels_on_axis`.
        volume_profile: a `core.volume_profile.VolumeProfile`, drawn as a
            horizontal bin histogram hugging the chart's right edge plus
            POC/VAH/VAL lines.
        weekly_high_low: a `structure.WeeklyHighLow`, drawn as PWH/PWL
            reference lines from the end of that week to the chart's right edge.
        swing_strengths: `scanning.structure_ext.classify_swing_strength`'s
            output, labeling each swing point Strong/Weak High/Low.
        structural_protection: `structure.classify_structural_protection`'s
            output (one label per entry in `swings`) -- a distinct "Strong/
            Weak" signal from `swing_strengths` (structural protection, not
            rejection aggression); requires `swings` to also be passed.
        swing_failure_patterns: `structure.find_swing_failure_patterns`'
            output, marked with a triangle at the sweeping candle's extreme
            (solid once confirmed, hollow while not).
        divergences: `{oscillator name: [core.divergence.Divergence]}`. Each
            draws two legs -- one across the price pivots, one across the
            oscillator's own panel when that panel is on screen.
        sfp_liquidity_combos: `sfp_liquidity.find_sfp_liquidity_combos`'
            output -- the subset of those SFPs that landed on an unswept
            liquidity pool (BigBeluga Market Concepts lesson 13), drawn
            larger and in their own colour so they stand out from the
            ordinary sweeps around them.
        entry_markers: `(zone, pd_array.zone_entry_prices(df, zone))` tuples
            -- marks each zone's aggressive ("A") / conservative ("C")
            entry price just left of the zone.
        embedded_volume_profiles: `(VolumeProfile, x0, x1)` tuples, one per
            setup window (e.g. a Volume Accumulation/Rejection `TradeLevel`'s
            own `window_start`/`window_end`) -- rendered as a volume-profile
            histogram anchored inside that window's own bounding box.
        trend_matrix: `trend_matrix.compute_trend_matrix`'s output -- a
            faithful port of BigBeluga's "Market Structure Trend Matrix"
            Pine indicator, a genuinely different market-structure model
            from `swings`/`events` above (see that module's docstring).
            Drawn as an overlay on the price panel: ChoCh flip lines/
            labels, the ATR trailing stop (colored per active direction,
            shaded to price), and the infinite target ladder.
        trend_matrix_show_stop: hides just the trailing-stop line/fill
            when False, keeping the flips and target ladder -- mirrors
            the Pine source's own `showStop` input.
        trend_projection: `core.indicators.linear_trend_projection`'s
            output -- a linear-regression fit over the recent lookback
            window (solid) plus its forward projection (dashed).
        swing_trendlines: `core.trendlines.find_swing_trendlines`'s
            output -- the longest valid up/down support/resistance
            trendline(s) connecting swing points, extended to the chart's
            last bar.
        wave_count: the best-scoring `core.waves.find_wave_counts` result
            -- a single Elliott count drawn as a labelled polyline, with its
            Fibonacci-conformance score in the legend.
        sr_levels: `core.sr_map.build_sr_map`'s output -- the pruned,
            ranked map of horizontal S/R zones, typically built from
            separately fetched higher-timeframe bars and projected onto this
            chart. Distinct from `swing_trendlines` (sloped) and from
            `liquidity_levels` (extremes price has *not* yet taken).
        liquidity_levels: `core.liquidity.find_liquidity_levels`'s output
            -- unswept swing highs/lows as standing buyside/sellside
            liquidity, plus the recently swept ones faded.
        trades: your own executed buys/sells for this symbol (see
            `dashboard_api.chart_service`), drawn as triangles at the fill
            price and labelled with the share count.
        candlestick_patterns: `core.patterns.candlestick_patterns.
            CandlestickPatternDetector.detect_all_patterns`' output, already
            filtered to the patterns the caller asked for -- each drawn as a
            bounding box over its own candles, green bullish / red bearish,
            with the most recent few labelled.
        smc_internal_structure, smc_swing_structure: `core.smc_luxalgo.
            detect_structure_events`'s output for the internal (size=5)
            and swing (size=`swings_length`, default 50) pivot mechanisms
            respectively -- a distinct BOS/ChoCH model from `events`
            above (LuxAlgo's "leg" pivots, not a symmetric fractal).
            Internal draws dashed, swing draws solid.
        smc_internal_order_blocks, smc_swing_order_blocks: `core.
            smc_luxalgo.find_order_blocks`'s output for each structure
            level -- anchored to the single most-extreme candle across
            the whole impulse leg, unlike `zones["ob"]`'s "last opposite
            candle" rule.
        smc_equal_highs_lows: `core.smc_luxalgo.find_equal_highs_lows`'s
            output -- dotted EQH/EQL connectors.
        smc_fair_value_gaps: `core.smc_luxalgo.find_fair_value_gaps`'s
            output -- a stricter, auto-thresholded FVG variant, distinct
            from `fvgs` above.
        smc_mtf_levels: `{"D"/"W"/"M": core.smc_luxalgo.
            SmcPriorPeriodLevel}` -- prior-period high/low projected
            forward, labeled PDH/PDL, PWH/PWL, PMH/PML.
        smc_strong_weak: `core.smc_luxalgo.compute_strong_weak_high_low`'s
            `(top, bottom)` tuple -- a single current snapshot, not a
            historical series.
        smc_premium_discount_zones: `core.smc_luxalgo.
            compute_premium_discount_zones`'s output -- thin bands at the
            extremes and midpoint, a very different convention from
            `dealing_range`'s classic 50/50 split.
        subcharts: ordered list of bottom-panel ids to add below Price --
            any of "volume", "rsi", "macd", "volume_delta", "cvd" (see
            `_SUBCHART_RENDERERS`). Each one's backing column(s) must
            already be on `df` (`core.indicators.rsi`/`macd`/
            `volume_delta`/`cumulative_volume_delta`; "volume" just needs
            `df["volume"]`, always present) -- this function only renders,
            it doesn't compute.
            Backward-compat: `None` (the default -- existing callers like
            `screener/ui/app.py` never pass this) means "Volume only", the
            traditional always-on panel. An explicit list (including `[]`)
            is followed exactly -- e.g. the dashboard passing `[]` means no
            sub-charts at all, not even Volume. Either way, if "rsi" isn't
            requested but `df["rsi14"]` is present anyway (another
            backward-compat case), an RSI panel is still added.
        subcharts_stepped: True when the sub-chart columns were computed on
            a *different* timeframe than `df` itself and forward-filled
            onto `df`'s bars (see `dashboard_api.chart_service.build_chart`'s
            `indicator_ktype`) -- draws RSI/MACD/Signal/CVD as a step line
            (flat until the next higher-timeframe bar closes, then a sharp
            jump) instead of a diagonal interpolation between repeated
            values, matching TradingView's "indicator on a higher
            timeframe" convention. Ignored when `subcharts` was computed on
            `df`'s own timeframe (the default).
    """
    effective_subcharts = ["volume"] if subcharts is None else list(subcharts)
    if "rsi" not in effective_subcharts and "rsi14" in df.columns and df["rsi14"].notna().any():
        effective_subcharts.append("rsi")

    n_sub = len(effective_subcharts)
    rows = 1 + n_sub
    if n_sub == 0:
        row_heights = [1.0]
    else:
        # price_h=0.7 for a single panel (e.g. just Volume) reproduces the
        # original fixed price/volume split exactly; each additional panel
        # narrows price's share and splits the rest evenly.
        price_h = 0.7 if n_sub == 1 else 0.55
        sub_h = (1.0 - price_h) / n_sub
        row_heights = [price_h] + [sub_h] * n_sub

    fig = make_subplots(rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=row_heights)

    fig.add_trace(
        go.Candlestick(
            x=df.index, open=df["open"], high=df["high"], low=df["low"], close=df["close"],
            name=code, increasing_line_color="#26a69a", decreasing_line_color="#ef5350",
        ),
        row=1, col=1,
    )
    _add_price_overlays(fig, df, row=1)

    if dealing_range is not None:
        _add_pd_zone(fig, dealing_range, df.index[0], df.index[-1], row=1)
    if fvgs:
        _add_fvgs(fig, fvgs, row=1)
    if zones:
        for kind, zone_list in zones.items():
            if zone_list:
                _add_pd_array_zones(fig, zone_list, kind, row=1)
    if trade_levels:
        _add_trade_levels(fig, trade_levels, row=1)
    if entry_markers:
        _add_entry_markers(fig, entry_markers, row=1)
    if volume_profile is not None:
        _add_volume_profile(fig, volume_profile, df.index, row=1)
    if vwap_band_profile is not None:
        _add_vwap_band_profile(fig, vwap_band_profile, row=1)
    if corporate_actions:
        _add_corporate_actions(fig, corporate_actions, df, row=1)
    if embedded_volume_profiles:
        for profile, x0, x1 in embedded_volume_profiles:
            _add_embedded_volume_profile(fig, profile, x0, x1, row=1)
    if weekly_high_low is not None:
        _add_weekly_high_low(fig, weekly_high_low, df.index[-1], row=1)
    if swings:
        _add_swings(fig, swings, row=1)
    if events:
        _add_events(fig, events, row=1)
    if swing_strengths:
        _add_swing_strength_labels(fig, swing_strengths, row=1)
    if swings and structural_protection:
        _add_structural_protection_labels(fig, swings, structural_protection, row=1)
    if swing_failure_patterns:
        _add_swing_failure_patterns(fig, swing_failure_patterns, row=1)
    if sfp_liquidity_combos:
        _add_sfp_liquidity_combos(fig, sfp_liquidity_combos, row=1)
    if divergences:
        for osc_name, found in divergences.items():
            if not found:
                continue
            # The panel's row, when it is showing. `effective_subcharts` is
            # local to this function and nothing else can compute this, which
            # is why the lookup happens here rather than in the renderer.
            panel = _DIVERGENCE_PANELS.get(osc_name)
            osc_row = (
                effective_subcharts.index(panel) + 2
                if panel in effective_subcharts else None
            )
            _add_divergences(fig, found, row=1, osc_row=osc_row)
    if trend_matrix is not None:
        _add_trend_matrix(fig, df, trend_matrix, row=1, show_stop=trend_matrix_show_stop)
    if trend_projection is not None:
        _add_trend_projection(fig, trend_projection, row=1)
    if swing_trendlines:
        _add_swing_trendlines(fig, swing_trendlines, row=1)
    if candlestick_patterns:
        _add_candlestick_patterns(fig, df, candlestick_patterns, row=1)
    if trades:
        _add_trade_markers(fig, df, trades, row=1)
    if liquidity_levels:
        _add_liquidity_levels(fig, liquidity_levels, df.index[-1], row=1)
    if sr_levels:
        _add_sr_map(fig, sr_levels, df.index[0], df.index[-1], row=1)

    # Terrain first, then the agreement drawn over it -- a cluster sitting on
    # an HVN should read as sitting on it.
    if volume_nodes:
        _add_volume_nodes(fig, volume_nodes, df.index[0], df.index[-1], row=1)

    if key_level_clusters:
        _add_key_level_clusters(fig, key_level_clusters, df.index[0], df.index[-1], row=1)

    if wave_entries:
        _add_wave_entries(fig, wave_entries, df.index[-1], row=1)

    if opening_ranges:
        _add_opening_ranges(fig, opening_ranges, opening_range_breaks or [], row=1)

    if channel is not None:
        _add_channel(fig, channel, df, row=1)
    if wave_count is not None:
        _add_wave_count(fig, wave_count, row=1)
    if smc_internal_structure:
        _add_smc_structure(fig, smc_internal_structure, row=1, internal=True)
    if smc_swing_structure:
        _add_smc_structure(fig, smc_swing_structure, row=1, internal=False)
    if smc_internal_order_blocks:
        _add_smc_order_blocks(fig, smc_internal_order_blocks, row=1, internal=True)
    if smc_swing_order_blocks:
        _add_smc_order_blocks(fig, smc_swing_order_blocks, row=1, internal=False)
    if smc_equal_highs_lows:
        _add_smc_equal_highs_lows(fig, smc_equal_highs_lows, row=1)
    if smc_fair_value_gaps:
        _add_smc_fair_value_gaps(fig, smc_fair_value_gaps, row=1)
    if smc_mtf_levels:
        _add_smc_mtf_levels(fig, smc_mtf_levels, df.index[-1], row=1)
    if smc_strong_weak and (smc_strong_weak[0] is not None or smc_strong_weak[1] is not None):
        _add_smc_strong_weak(fig, smc_strong_weak[0], smc_strong_weak[1], df.index[-1], row=1)
    if smc_premium_discount_zones:
        _add_smc_premium_discount_zones(fig, smc_premium_discount_zones, df.index[-1], row=1)

    for i, sub_id in enumerate(effective_subcharts):
        renderer = _SUBCHART_RENDERERS.get(sub_id)
        if renderer is not None:
            renderer(fig, df, row=2 + i, stepped=subcharts_stepped)

    # 800px comfortably fits price+volume+one panel (the pre-subcharts
    # baseline); each additional stacked panel beyond that gets its own
    # slice of extra height so it doesn't get squeezed unreadably thin.
    height = 800 + max(0, rows - 3) * 150

    fig.update_layout(
        title=dict(text=title or f"{code} — interactive chart", x=0.01, xanchor="left"),
        height=height,
        legend=dict(orientation="h", yanchor="top", y=-0.08, xanchor="left", x=0),
        margin=dict(l=50, r=50, t=60, b=80),
        template="plotly_white",
        hovermode="x",
    )
    fig.update_xaxes(rangeslider_visible=False, row=1, col=1)
    apply_crosshair(fig)
    _apply_rangebreaks(fig, df)
    return fig

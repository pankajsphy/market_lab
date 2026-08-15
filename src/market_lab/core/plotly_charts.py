"""Interactive Plotly version of analyze.py's static candlestick chart.

Same building blocks as the matplotlib/mplfinance charts elsewhere in this
package (indicator overlays, volume, RSI, market structure, PD zone, Fair
Value Gaps) -- just rendered as a single zoomable/pannable Plotly figure with
hover tooltips instead of a saved PNG.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .pd_array import DealingRange, FairValueGap
from .structure import StructureEvent, SwingPoint

_OVERLAY_COLORS = {
    "sma20": "#1f77b4",
    "sma50": "#ff7f0e",
    "ema20": "#2ca02c",
    "ema50": "#d62728",
    "vwap": "#9467bd",
    "avwap": "#8c564b",
}
_SWING_BUCKET_COLORS = {"bullish": "#1a9850", "bearish": "#d73027", "neutral": "#666666"}
_EVENT_COLORS = {"BOS": "#1f77b4", "ChoCH": "#e6790a"}


def _swing_bucket(label: str | None) -> str:
    if label in ("HH", "HL"):
        return "bullish"
    if label in ("LH", "LL"):
        return "bearish"
    return "neutral"


def _add_price_overlays(fig: go.Figure, df: pd.DataFrame, row: int) -> None:
    for col, color in _OVERLAY_COLORS.items():
        if col in df.columns and df[col].notna().any():
            fig.add_trace(
                go.Scatter(x=df.index, y=df[col], mode="lines", name=col, line=dict(width=1.3, color=color)),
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


def _add_events(fig: go.Figure, events: list[StructureEvent], row: int) -> None:
    for label, color in _EVENT_COLORS.items():
        subset = [e for e in events if e.label == label]
        if not subset:
            continue
        for e in subset:
            fig.add_shape(
                type="line", x0=e.level_date, x1=e.date, y0=e.price, y1=e.price,
                line=dict(color=color, dash="dash", width=1.2), row=row, col=1,
            )
        fig.add_trace(
            go.Scatter(
                x=[e.date for e in subset],
                y=[e.price for e in subset],
                mode="markers",
                marker=dict(
                    symbol=["triangle-up" if e.direction == "bullish" else "triangle-down" for e in subset],
                    size=10, color=color,
                ),
                text=[e.direction for e in subset],
                name=f"{label} ({'break of structure' if label == 'BOS' else 'change of character'})",
                hovertemplate=f"{label} (%{{text}}): %{{y:.2f}}<extra></extra>",
            ),
            row=row, col=1,
        )


def _add_pd_zone(fig: go.Figure, dealing_range: DealingRange, x0, x1, row: int) -> None:
    fig.add_shape(
        type="rect", x0=x0, x1=x1, y0=dealing_range.equilibrium, y1=dealing_range.high,
        fillcolor="red", opacity=0.06, line_width=0, layer="below", row=row, col=1,
    )
    fig.add_shape(
        type="rect", x0=x0, x1=x1, y0=dealing_range.low, y1=dealing_range.equilibrium,
        fillcolor="green", opacity=0.06, line_width=0, layer="below", row=row, col=1,
    )
    fig.add_shape(
        type="line", x0=x0, x1=x1, y0=dealing_range.equilibrium, y1=dealing_range.equilibrium,
        line=dict(color="gray", dash="dot", width=1), row=row, col=1,
    )
    for y, text, color in (
        (dealing_range.high, "Premium", "firebrick"),
        (dealing_range.low, "Discount", "seagreen"),
        (dealing_range.equilibrium, "EQ", "gray"),
    ):
        fig.add_annotation(
            x=x1, y=y, text=text, showarrow=False, xanchor="right", yanchor="bottom",
            font=dict(color=color, size=10), row=row, col=1,
        )


def _add_fvgs(fig: go.Figure, fvgs: list[FairValueGap], row: int) -> None:
    for gap in fvgs:
        color = "green" if gap.type == "bullish" else "red"
        fig.add_shape(
            type="rect", x0=gap.start_date, x1=gap.end_date, y0=gap.bottom, y1=gap.top,
            fillcolor=color, opacity=0.10 if gap.filled else 0.22, line_width=0, layer="below",
            row=row, col=1,
        )


def _add_volume(fig: go.Figure, df: pd.DataFrame, row: int) -> None:
    colors = ["#26a69a" if c >= o else "#ef5350" for o, c in zip(df["open"], df["close"])]
    fig.add_trace(
        go.Bar(x=df.index, y=df["volume"], marker_color=colors, name="Volume", showlegend=False),
        row=row, col=1,
    )


def _add_rsi(fig: go.Figure, df: pd.DataFrame, row: int) -> None:
    fig.add_trace(
        go.Scatter(x=df.index, y=df["rsi14"], mode="lines", name="RSI(14)", line=dict(color="#7f7f7f")),
        row=row, col=1,
    )
    fig.add_hline(y=70, line=dict(color="red", dash="dot", width=1), row=row, col=1)
    fig.add_hline(y=30, line=dict(color="green", dash="dot", width=1), row=row, col=1)
    fig.update_yaxes(range=[0, 100], row=row, col=1)


def build_interactive_chart(
    code: str,
    df: pd.DataFrame,
    swings: list[SwingPoint] | None = None,
    events: list[StructureEvent] | None = None,
    dealing_range: DealingRange | None = None,
    fvgs: list[FairValueGap] | None = None,
    title: str | None = None,
) -> go.Figure:
    """Build an interactive candlestick chart: price (+ any of sma20/sma50/
    ema20/ema50/vwap/avwap already present as columns on `df`), volume, and
    -- if `df["rsi14"]` is present -- an RSI panel, with the same market
    structure (swings/BOS/ChoCH), premium/discount zone, and Fair Value Gap
    annotations as analyze.py's static charts. Hover for OHLCV, drag to zoom,
    double-click to reset, click legend entries to toggle traces.
    """
    has_rsi = "rsi14" in df.columns and df["rsi14"].notna().any()
    rows = 3 if has_rsi else 2
    row_heights = [0.6, 0.2, 0.2] if has_rsi else [0.7, 0.3]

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
    if swings:
        _add_swings(fig, swings, row=1)
    if events:
        _add_events(fig, events, row=1)

    _add_volume(fig, df, row=2)
    if has_rsi:
        _add_rsi(fig, df, row=3)

    fig.update_layout(
        title=dict(text=title or f"{code} — interactive chart", x=0.01, xanchor="left"),
        height=800,
        legend=dict(orientation="h", yanchor="top", y=-0.08, xanchor="left", x=0),
        margin=dict(l=50, r=50, t=60, b=80),
        template="plotly_white",
    )
    fig.update_xaxes(rangeslider_visible=False, row=1, col=1)
    return fig

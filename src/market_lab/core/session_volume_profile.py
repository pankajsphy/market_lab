"""Per-session Auto-Anchored Volume Profile: every trading session (one
calendar day of intraday bars) in the window gets its own Value Area box,
Point of Control line, and session-reset VWAP, plus the previous session's
High/Close/Low/VWAP projected forward as reference lines, and a stats panel
for the current session. See volume_profile.py for the single-anchor
version this builds on (same POC/Value-Area math, applied once per session
here instead of once for a whole user-chosen window).

Optionally overlays a *separate*, continuous whole-chart indicator: VWAP
with +/-1 and +/-2 standard-deviation bands, anchored at the start of the
rendered window by default.
"""

from __future__ import annotations

import math

import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from market_lab.core import pd_array
from market_lab.core.indicators import anchored_vwap
from market_lab.core.ktypes import MINUTES_PER_BAR
from market_lab.core.sessions import Session, split_into_sessions
from market_lab.core.volume_profile import compute_volume_profile

# Generous bar-count cap on the whole fetch, so a large --sessions can't
# balloon into an enormous request. Matches topdown.MAX_STRUCTURE_BARS.
MAX_FETCH_BARS = 20000


def estimate_start_date(sessions_wanted: int, today) -> str:
    """Calendar days back to comfortably cover `sessions_wanted` trading
    sessions -- ~5/7 trading-day ratio, inflated and padded for holidays.
    Erring long here is fine (unlike moomoo_client.py's own estimator):
    we pass this `start` alongside a generous max_count, and only ever use
    the most recent `sessions_wanted` sessions actually returned.
    """
    import datetime as dt

    calendar_days = math.ceil(sessions_wanted * 1.6) + 5
    return (today - dt.timedelta(days=calendar_days)).isoformat()


def estimate_max_count(sessions_wanted: int, ktype: str) -> int:
    """Generous bar-count cap so the fetch comfortably covers
    `sessions_wanted` sessions at `ktype`'s resolution -- ~6.5h US session,
    the same style of approximation moomoo_client.py's own estimator uses.
    """
    bars_per_session = max(390 // MINUTES_PER_BAR.get(ktype, 1440), 1)
    return min(max(math.ceil(sessions_wanted * bars_per_session * 1.5), sessions_wanted * 5), MAX_FETCH_BARS)


def build_sessions(df: pd.DataFrame, bins: int, value_area_pct: float) -> list[Session]:
    """Split `df` into sessions and compute each one's own volume profile
    and session-reset VWAP. Does not set start_idx/end_idx -- callers set
    those via `assign_positions` after trimming to the sessions actually
    shown (positions depend on which sessions survive that trim).
    """
    sessions = split_into_sessions(df)
    for s in sessions:
        s.profile = compute_volume_profile(s.df, num_bins=bins, value_area_pct=value_area_pct)
        s.vwap = anchored_vwap(s.df)
    return sessions


def assign_positions(sessions: list[Session]) -> None:
    """Set start_idx/end_idx in place -- row positions in the concatenation
    of these sessions' own DataFrames (i.e. the chart_df the caller builds
    from exactly this list), which is what mplfinance's row-indexed x-axis
    and every zone/line overlay below are expressed in terms of.
    """
    offset = 0
    for s in sessions:
        n = len(s.df)
        s.start_idx, s.end_idx = offset, offset + n - 1
        offset += n


def plot_session_profile_histogram_on_axis(ax, session: Session, max_width_frac: float = 0.5) -> None:
    """Draw one session's volume profile as blocky bars hugging that
    session's own left edge (start_idx), growing rightward -- gray for
    bins outside the Value Area, gold for bins inside it. Uses a
    generously high zorder so bars draw above mplfinance's candles (see
    volume_profile.plot_volume_profile_on_axis's docstring for why).
    """
    profile = session.profile
    if profile is None:
        return

    x0 = session.start_idx
    span = session.end_idx - session.start_idx + 1
    max_vol = max((b.volume for b in profile.bins), default=0) or 1.0

    for i, b in enumerate(profile.bins):
        width = max_width_frac * span * (b.volume / max_vol)
        in_va = profile.va_low_index <= i <= profile.va_high_index
        color = "#f9a825" if in_va else "#9e9e9e"
        ax.fill_betweenx([b.low, b.high], x0, x0 + width, color=color, alpha=0.7, zorder=5, linewidth=0)


def plot_projected_levels_on_axis(ax, prev_session: Session, right_edge_idx: int) -> None:
    """Draw the previous session's High/Close/Low/VWAP-at-close as
    horizontal reference lines projected from that session's end to the
    chart's right edge, each labeled at the right edge.
    """
    prev_df = prev_session.df
    x0 = prev_session.end_idx
    levels = [
        ("pH", float(prev_df["high"].max()), "#616161", "--"),
        ("pC", float(prev_df["close"].iloc[-1]), "#212121", "--"),
        ("pL", float(prev_df["low"].min()), "#616161", "--"),
        ("pVWAP", float(prev_session.vwap.iloc[-1]), "#8e24aa", "-."),
    ]
    for label, level, color, ls in levels:
        ax.hlines(y=level, xmin=x0, xmax=right_edge_idx, colors=color, linestyles=ls, linewidth=1.0, zorder=6)
        ax.annotate(
            label, xy=(right_edge_idx, level), xytext=(3, 0), textcoords="offset points",
            fontsize=7.5, color=color, fontweight="bold", va="center", clip_on=False,
        )


def plot_vwap_bands_on_axis(ax, bands: pd.DataFrame) -> None:
    """Continuous whole-chart VWAP + 1/2 standard-deviation bands (opt-in
    via --vwap-bands) -- drawn at a lower zorder than the per-session
    overlays (1-3 vs. 5-6+) so those stay crisp on top of this background layer.
    """
    x = range(len(bands))
    ax.fill_between(x, bands["lower_2"], bands["upper_2"], color="#2e7d32", alpha=0.08, zorder=1, linewidth=0)
    ax.fill_between(x, bands["lower_1"], bands["upper_1"], color="#2e7d32", alpha=0.15, zorder=2, linewidth=0)
    ax.plot(x, bands["vwap"], color="#2e7d32", linewidth=1.3, zorder=3)


def format_session_stats(session: Session, current_price: float, value_area_pct: float) -> str:
    """Text shared by the chart's stats panel and the stdout report for
    `session`.

    % distance of a level L from current price P is `(L - P) / P * 100` --
    positive means L sits above current price, negative means below (same
    sign convention as indicators.summary_stats's total_return_pct).
    """
    profile = session.profile
    df = session.df
    lines = [
        f"{session.date}  ({len(df)} bars)",
        f"Range: {float(df['low'].min()):.2f} - {float(df['high'].max()):.2f}",
    ]
    if profile is None:
        lines.append("(not enough price range for a profile)")
        return "\n".join(lines)

    def pct(level: float) -> float:
        return (level - current_price) / current_price * 100

    session_vwap = float(session.vwap.iloc[-1])
    lines += [
        f"PoC   {profile.poc_price:.2f}   ({pct(profile.poc_price):+.2f}%)",
        f"VAH   {profile.vah:.2f}   ({pct(profile.vah):+.2f}%)",
        f"VAL   {profile.val:.2f}   ({pct(profile.val):+.2f}%)",
        f"VWAP  {session_vwap:.2f}   ({pct(session_vwap):+.2f}%)",
        f"Value Area: {value_area_pct * 100:.0f}%",
    ]
    return "\n".join(lines)


def build_text_report(code: str, ktype: str, sessions: list[Session], current_price: float, value_area_pct: float) -> str:
    lines = ["=" * 64, f"{code} — Per-Session Anchored Volume Profile ({ktype})", "=" * 64]
    lines.append(f"\n{len(sessions)} session(s): {sessions[0].date} -> {sessions[-1].date}")
    lines.append("\nCurrent session:")
    lines.append(format_session_stats(sessions[-1], current_price, value_area_pct))
    return "\n".join(lines)


def plot_session_volume_profile_chart(
    code: str,
    chart_df: pd.DataFrame,
    sessions: list[Session],
    prev_session: Session | None,
    bands: pd.DataFrame | None,
    value_area_pct: float,
    profile_width_frac: float,
    output_path: str,
) -> None:
    ohlc = chart_df.rename(
        columns={"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
    )[["Open", "High", "Low", "Close", "Volume"]]

    fig, axlist = mpf.plot(
        ohlc,
        type="candle",
        style="yahoo",
        volume=True,
        panel_ratios=(3, 1),
        figsize=(14, 8),
        title=f"\n{code} — Per-Session Anchored Volume Profile",
        returnfig=True,
        warn_too_much_data=len(chart_df) + 1,
    )
    ax_price = axlist[0]

    if bands is not None:
        plot_vwap_bands_on_axis(ax_price, bands)

    right_edge_idx = len(chart_df) - 1

    va_zones = [
        pd_array.PDArrayZone(
            kind="session_va", type="bullish",
            start_date=s.start_idx, end_date=s.end_idx,
            bottom=s.profile.val, top=s.profile.vah,
        )
        for s in sessions if s.profile is not None
    ]
    if va_zones:
        pd_array.plot_zones_on_axis(ax_price, va_zones, x_for=lambda i: i, kind="session_va", alpha=0.12)

    for i, s in enumerate(sessions):
        if i > 0:
            ax_price.axvline(s.start_idx - 0.5, color="gray", linestyle=":", linewidth=0.8, zorder=2)

        if s.profile is not None:
            ax_price.hlines(
                y=s.profile.poc_price, xmin=s.start_idx, xmax=s.end_idx,
                colors="red", linewidth=1.4, zorder=6,
            )
            plot_session_profile_histogram_on_axis(ax_price, s, max_width_frac=profile_width_frac)

        xs = range(s.start_idx, s.end_idx + 1)
        ax_price.plot(xs, s.vwap.values, color="#1565c0", linewidth=1.1, zorder=6)

    if prev_session is not None:
        plot_projected_levels_on_axis(ax_price, prev_session, right_edge_idx)

    # Top-left, not top-right: the projected pH/pC/pL/pVWAP labels also sit
    # at the right edge, and would otherwise collide with this box.
    current_price = float(chart_df["close"].iloc[-1])
    stats_text = format_session_stats(sessions[-1], current_price, value_area_pct)
    ax_price.text(
        0.015, 0.985, stats_text, transform=ax_price.transAxes, fontsize=8, family="monospace",
        ha="left", va="top", zorder=10,
        bbox=dict(boxstyle="round,pad=0.5", facecolor="white", edgecolor="#999999", alpha=0.9),
    )

    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

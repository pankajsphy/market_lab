"""Anchored Volume Profile: how traded volume is distributed across price
levels from a chosen anchor date through the most recent bar.

An anchor date is picked (e.g. a swing low, an earnings date, the start of a
range) and every bar from there to today is binned by price, with that bar's
full volume assigned to the bin containing its typical price
`(high + low + close) / 3` -- a common simplification when only OHLCV bars
are available (no tick-level data). This gives:

- **Point of Control (POC)** -- the price bin with the most volume, often
  read as the "fair value"/consensus price for the anchored window.
- **Value Area (VAH/VAL)** -- the price band capturing `--value-area-pct`
  (default 70%) of total volume, built by expanding outward from the POC
  bin one bin at a time, always adding whichever neighboring bin (above or
  below the current band) has more volume, until the target is reached.
"""

from __future__ import annotations

from dataclasses import dataclass

import matplotlib.lines as mlines
import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd


@dataclass(kw_only=True)
class ProfileBin:
    low: float
    high: float
    volume: float


@dataclass(kw_only=True)
class VolumeProfile:
    bins: list[ProfileBin]
    low: float
    high: float
    bin_size: float
    poc_index: int
    poc_price: float
    poc_volume: float
    va_low_index: int
    va_high_index: int
    val: float
    vah: float
    va_volume_pct: float
    total_volume: float


def compute_volume_profile(df: pd.DataFrame, num_bins: int = 24, value_area_pct: float = 0.70) -> VolumeProfile | None:
    """Bin `df`'s volume by price level and locate the POC + Value Area.

    Args:
        df: DataFrame with 'high', 'low', 'close', 'volume' columns -- the
            anchored window (already sliced to start at the anchor date).
        num_bins: number of equal-width price bins spanning [low, high] of
            the whole window (default 24).
        value_area_pct: fraction of total volume the Value Area should
            capture, expanding outward from the POC (default 0.70, the
            common convention).

    Returns:
        A VolumeProfile, or None if the window is empty or has zero price range.
    """
    if df.empty:
        return None

    low, high = float(df["low"].min()), float(df["high"].max())
    if high <= low:
        return None

    bin_size = (high - low) / num_bins
    volumes = [0.0] * num_bins

    typical_price = (df["high"] + df["low"] + df["close"]) / 3
    for price, vol in zip(typical_price, df["volume"]):
        idx = int((price - low) / bin_size)
        idx = min(max(idx, 0), num_bins - 1)  # clamp: the window's own high sits exactly on the top edge
        volumes[idx] += float(vol)

    bins = [
        ProfileBin(low=low + i * bin_size, high=low + (i + 1) * bin_size, volume=volumes[i])
        for i in range(num_bins)
    ]

    total_volume = sum(volumes)
    poc_index = max(range(num_bins), key=lambda i: volumes[i])

    lo_i = hi_i = poc_index
    va_volume = volumes[poc_index]
    target = value_area_pct * total_volume
    while va_volume < target and (lo_i > 0 or hi_i < num_bins - 1):
        vol_below = volumes[lo_i - 1] if lo_i > 0 else -1
        vol_above = volumes[hi_i + 1] if hi_i < num_bins - 1 else -1
        if vol_above >= vol_below:
            hi_i += 1
            va_volume += volumes[hi_i]
        else:
            lo_i -= 1
            va_volume += volumes[lo_i]

    return VolumeProfile(
        bins=bins,
        low=low,
        high=high,
        bin_size=bin_size,
        poc_index=poc_index,
        poc_price=low + (poc_index + 0.5) * bin_size,
        poc_volume=volumes[poc_index],
        va_low_index=lo_i,
        va_high_index=hi_i,
        val=low + lo_i * bin_size,
        vah=low + (hi_i + 1) * bin_size,
        va_volume_pct=(va_volume / total_volume * 100) if total_volume else 0.0,
        total_volume=total_volume,
    )


def classify_relative_to_profile(price: float, profile: VolumeProfile) -> str:
    """Where `price` sits relative to the Value Area: above/below/inside."""
    if price > profile.vah:
        return "above value area"
    if price < profile.val:
        return "below value area"
    return "inside value area"


def plot_volume_profile_on_axis(ax, profile: VolumeProfile, max_width_frac: float = 0.22) -> None:
    """Draw the profile as horizontal bars hugging the right edge of `ax`'s
    current view, plus a POC line and a shaded Value Area band.

    Call this *after* the price series is already plotted on `ax` -- it
    reads the axis's current x-limits to size the bars, then restores them
    (drawing bars in data coordinates can otherwise nudge autoscale). Uses a
    generously high zorder so the bars/line draw on top of candlesticks --
    mplfinance's candle patches otherwise default to a zorder above plain
    Artists added later, hiding the profile behind them.
    """
    xmin, xmax = ax.get_xlim()
    span = xmax - xmin
    max_vol = max((b.volume for b in profile.bins), default=0) or 1.0

    for b in profile.bins:
        width = max_width_frac * span * (b.volume / max_vol)
        is_poc = b.low <= profile.poc_price < b.high
        color = "tab:orange" if is_poc else "tab:blue"
        alpha = 0.65 if is_poc else 0.3
        ax.fill_betweenx([b.low, b.high], xmax - width, xmax, color=color, alpha=alpha, zorder=5, linewidth=0)

    ax.axhspan(profile.val, profile.vah, color="tab:blue", alpha=0.05, zorder=0)
    ax.axhline(profile.poc_price, color="tab:orange", linestyle="--", linewidth=1, zorder=6)

    trans = ax.get_yaxis_transform()  # x in axes-fraction, y in data coords
    ax.text(0.995, profile.poc_price, " POC", color="tab:orange", fontsize=7.5, ha="right", va="bottom", fontweight="bold", transform=trans, zorder=6)
    ax.text(0.995, profile.vah, " VAH", color="tab:blue", fontsize=7, ha="right", va="bottom", transform=trans, zorder=6)
    ax.text(0.995, profile.val, " VAL", color="tab:blue", fontsize=7, ha="right", va="top", transform=trans, zorder=6)

    ax.set_xlim(xmin, xmax)


def plot_anchored_profile_line_chart(code: str, df: pd.DataFrame, profile: VolumeProfile, anchor_date, output_path: str) -> None:
    fig, (ax_price, ax_vol) = plt.subplots(
        2, 1, figsize=(11, 7), sharex=True, gridspec_kw={"height_ratios": [3, 1]}
    )

    ax_price.plot(df.index, df["close"], color="black", linewidth=1.2, label="Close")
    ax_price.axvline(anchor_date, color="gray", linestyle=":", linewidth=1.2, label="Anchor")
    plot_volume_profile_on_axis(ax_price, profile)
    ax_price.set_title(f"{code} — Anchored Volume Profile (from {anchor_date.date()})", loc="left")
    ax_price.set_ylabel("Price")
    ax_price.grid(alpha=0.3)
    ax_price.legend(loc="upper left", fontsize=8)

    ax_vol.bar(df.index, df["volume"], color="tab:gray", width=1.0)
    ax_vol.set_ylabel("Volume")
    ax_vol.grid(alpha=0.3)

    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def plot_anchored_profile_candle_chart(code: str, df: pd.DataFrame, profile: VolumeProfile, anchor_date, output_path: str) -> None:
    """Same as plot_anchored_profile_line_chart, but OHLC candlesticks via
    mplfinance. mplfinance's candle axis is row-indexed (0..n-1), not real
    dates, but plot_volume_profile_on_axis only reads the axis's current
    x-limits so it works unchanged; the anchor is always the first bar
    (position 0), since the fetched window itself starts at the anchor date.
    """
    ohlc = df.rename(
        columns={"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
    )[["Open", "High", "Low", "Close", "Volume"]]

    fig, axlist = mpf.plot(
        ohlc,
        type="candle",
        style="yahoo",
        volume=True,
        panel_ratios=(3, 1),
        figsize=(11, 7),
        title=f"\n{code} — Anchored Volume Profile (from {anchor_date.date()})",
        returnfig=True,
    )
    ax_price = axlist[0]

    plot_volume_profile_on_axis(ax_price, profile)
    ax_price.axvline(0, color="gray", linestyle=":", linewidth=1.2)

    anchor_handle = mlines.Line2D([], [], color="gray", linestyle=":", linewidth=1.2, label="Anchor")
    ax_price.legend(handles=[anchor_handle], loc="upper left", fontsize=8)

    fig.savefig(output_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

"""Volume Profile shape classification: D-profile, P-profile, b-profile, and
Thin profile, per the book's "Volume Profile: Different profiles and their
application" chapter. Built entirely on
`market_lab.core.volume_profile.compute_volume_profile` -- this module reads
an already-computed VolumeProfile and labels its shape; it doesn't rebin
anything itself.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
from market_lab.core.volume_profile import VolumeProfile, compute_volume_profile


def profile_over_window(
    df: pd.DataFrame, start, end, *, num_bins: int = 24, value_area_pct: float = 0.70
) -> VolumeProfile | None:
    """`compute_volume_profile` over `df.loc[start:end]` -- the sub-window
    slice every setup detector needs (a rotation area, a trend's volume
    cluster, a rejection's candle range, ...) to build its own local
    profile and read off its POC as a trade level.
    """
    return compute_volume_profile(df.loc[start:end], num_bins=num_bins, value_area_pct=value_area_pct)


def _volume_above(profile: VolumeProfile, price: float) -> float:
    """Total profile volume at/above `price`, apportioning a bin's volume
    by the fraction of its width that lies above `price` when `price`
    falls inside that bin (so the split isn't sensitive to bin alignment).
    """
    total = 0.0
    for b in profile.bins:
        if b.low >= price:
            total += b.volume
        elif b.high > price:
            frac = (b.high - price) / (b.high - b.low) if b.high > b.low else 0.0
            total += b.volume * frac
    return total


@dataclass(kw_only=True)
class ProfileShapeResult:
    shape: str  # "D" | "P" | "b" | "thin" | "unclassified"
    poc_position: float  # 0 (bottom of the window's range) .. 1 (top)
    value_area_width_frac: float  # (vah - val) / (window high - low)
    upper_volume_frac: float  # fraction of total volume in the upper half of the window's range
    lower_volume_frac: float  # fraction of total volume in the lower half of the window's range


def classify_profile_shape(
    profile: VolumeProfile,
    *,
    thin_va_width_frac: float = 0.65,
    balanced_poc_band: tuple[float, float] = (0.35, 0.65),
    skew_volume_frac: float = 0.60,
) -> ProfileShapeResult:
    """Classify a VolumeProfile's shape into the book's four categories.

    Thin is checked first and takes priority over P/b/D. A strong trend
    revisits few price levels for long, so no single bin (or small cluster
    of bins) truly dominates -- reaching 70% of volume (the Value Area)
    then requires spanning most of the window's range, regardless of where
    the POC happens to sit. That's the opposite of D/P/b, where a real
    peak lets the Value Area stay a fairly small slice of the range.

    Otherwise:
    - **D**: POC roughly centered (within `balanced_poc_band`, a fraction
      of the window's range) and volume roughly balanced above/below the
      window's midpoint -- a balanced, rotating market (buyers and sellers
      in equilibrium).
    - **P**: POC in the upper part of the range *and* most of the volume
      also sits in the upper half (a thin tail from a quick climb, with a
      thick node built at the new high where price rotated) -- aggressive
      buyers, weak sellers.
    - **b**: the mirror of P -- POC in the lower part of the range and
      most volume in the lower half -- aggressive sellers, weak buyers.
    - **unclassified**: doesn't cleanly fit the above (a real market rarely
      matches the four idealized shapes exactly, per the book's own
      caveat).

    Args:
        profile: a VolumeProfile computed over the window of interest (e.g.
            one day's bars for the book's "1 day = 1 profile" convention,
            via `profile_over_window`).
        thin_va_width_frac: Value Area width (as a fraction of the window's
            full high-low range) *above* which the profile counts as
            "thin" (no real concentration).
        balanced_poc_band: POC-position range counted as "roughly centered",
            required for D and disqualifying for P/b.
        skew_volume_frac: fraction of total volume required on the "thick"
            side of the window's midpoint to call the shape P or b (so the
            thin-tail side is capped at `1 - skew_volume_frac`).
    """
    window_range = profile.high - profile.low
    poc_position = (profile.poc_price - profile.low) / window_range if window_range else 0.5
    va_width_frac = (profile.vah - profile.val) / window_range if window_range else 1.0

    midpoint = (profile.low + profile.high) / 2
    total = profile.total_volume or 1.0
    upper_frac = _volume_above(profile, midpoint) / total
    lower_frac = 1.0 - upper_frac
    thin_tail_cap = 1 - skew_volume_frac

    if va_width_frac > thin_va_width_frac:
        shape = "thin"
    elif poc_position > balanced_poc_band[1] and lower_frac <= thin_tail_cap:
        shape = "P"
    elif poc_position < balanced_poc_band[0] and upper_frac <= thin_tail_cap:
        shape = "b"
    elif balanced_poc_band[0] <= poc_position <= balanced_poc_band[1] and abs(upper_frac - lower_frac) <= thin_tail_cap:
        shape = "D"
    else:
        shape = "unclassified"

    return ProfileShapeResult(
        shape=shape,
        poc_position=poc_position,
        value_area_width_frac=va_width_frac,
        upper_volume_frac=upper_frac,
        lower_volume_frac=lower_frac,
    )

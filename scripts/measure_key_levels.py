"""Re-measure the numbers behind lessons 15 and 16.

Every figure quoted in `docs/key_levels.md` and in the two modules' docstrings
comes from here, so a reader who doubts one can re-run it rather than take it
on trust. Kept for the same reason as `verify_fvg_claim.py`.

    python scripts/measure_key_levels.py --census      # M1: node parameters
    python scripts/measure_key_levels.py --coverage    # M3: what "agreement" is worth
    python scripts/measure_key_levels.py --controlled  # the sweep that decided the floor

`--controlled` backtests the same detector against itself with only
`min_independence` changed. That is the honest test of lesson 16: comparing
`stacked_level_reaction` to a *different* setup compares two populations.
"""

from __future__ import annotations

import argparse
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core import key_levels as kl  # noqa: E402
from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.core.liquidity import find_liquidity_levels  # noqa: E402
from market_lab.core.pd_array import (  # noqa: E402
    compute_dealing_range,
    find_fair_value_gaps,
    find_order_blocks,
)
from market_lab.core.sr_map import build_sr_map, frames_from_single  # noqa: E402
from market_lab.core.structure import analyze_structure  # noqa: E402
from market_lab.core.volume_nodes import (  # noqa: E402
    NODE_BINS,
    compute_period_pocs,
    find_volume_nodes,
)
from market_lab.core.volume_profile import compute_volume_profile  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402


def _frames(ktype: str, lookback: int, min_bars: int) -> dict:
    out = {}
    for entry in load_watchlist():
        try:
            df = get_ohlcv(entry.ticker, ktype=ktype, lookback_days=lookback)
            if df is not None and len(df) >= min_bars:
                out[entry.ticker] = df
        except Exception:
            pass
    return out


def census() -> None:
    """M1 -- the bin width and thresholds that make a node findable."""
    frames = _frames("daily", 730, 120)
    print(f"frames: {len(frames)}\n")
    print(f"{'bins':>5} {'lvn_max':>8} | {'HVN med':>8} {'LVN med':>8} {'no LVN':>7} {'HVN cover':>10}")
    print("-" * 54)
    for num_bins in (24, 36, NODE_BINS):
        for lvn_max in (0.35, 0.50):
            hvn, lvn, cover, missing = [], [], [], 0
            for df in frames.values():
                profile = compute_volume_profile(df, num_bins=num_bins)
                if profile is None:
                    continue
                nodes = find_volume_nodes(profile, lvn_max_frac=lvn_max)
                highs = [n for n in nodes if n.kind == "hvn"]
                lows = [n for n in nodes if n.kind == "lvn"]
                hvn.append(len(highs))
                lvn.append(len(lows))
                missing += not lows
                span = profile.high - profile.low
                cover.append(sum(n.high - n.low for n in highs) / span * 100 if span else 0.0)
            print(f"{num_bins:>5} {lvn_max:>8.2f} | {st.median(hvn):>8.1f} {st.median(lvn):>8.1f}"
                  f" {missing / len(hvn) * 100:>6.0f}% {st.median(cover):>9.0f}%")


def _collect(df):
    swings, events = analyze_structure(df, lookback=3)
    as_of = df.index[-1]
    profile = compute_volume_profile(df, num_bins=NODE_BINS)
    nodes = find_volume_nodes(profile) if profile is not None else []

    levels = []
    levels += kl.from_prior_period(df)
    levels += kl.from_period_pocs(compute_period_pocs(df, num_bins=NODE_BINS))
    levels += kl.from_volume_nodes(nodes, known_from=as_of)
    levels += kl.from_profile(profile, known_from=as_of)
    frames = frames_from_single(df)
    if frames:
        levels += kl.from_sr_levels(build_sr_map(frames))
    levels += kl.from_liquidity(find_liquidity_levels(df, swings), index=df.index)
    levels += kl.from_zones(
        list(find_order_blocks(df, events))
        + list(find_fair_value_gaps(df, max_gaps_per_side=len(df))),
        as_of=as_of,
    )
    levels += kl.from_dealing_range(compute_dealing_range(swings), known_from=as_of)
    return levels, as_of


def coverage() -> None:
    """M3 -- how much of a chart's price range each agreement level covers.

    Coverage, not "does one exist anywhere": with ~50 levels on a frame the
    latter is 100% of tickers at every tolerance and answers nothing.
    """
    frames = _frames("daily", 730, 200)
    print(f"frames: {len(frames)}\n")
    print(f"{'merge_atr':>10} | {'>=2 fams':>9} {'>=3 fams':>9} {'>=4 fams':>9} | {'n>=3':>5}")
    print("-" * 52)

    def covered(clusters, lo, hi, threshold):
        spans, merged, total = sorted(
            (c.low, c.high) for c in clusters if c.independence >= threshold
        ), [], 0.0
        for a, b in spans:
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        for a, b in merged:
            total += max(0.0, min(b, hi) - max(a, lo))
        return total / (hi - lo) * 100 if hi > lo else 0.0

    for merge in (0.1, 0.25, 0.5):
        cov, counts = {2: [], 3: [], 4: []}, []
        for df in frames.values():
            try:
                levels, as_of = _collect(df)
                atr_now = float(compute_atr(df).iloc[-1])
                clusters = kl.build_key_levels(
                    levels, atr=atr_now, as_of=as_of, index=df.index,
                    merge_atr=merge, min_independence=1,
                )
            except Exception:
                continue
            lo, hi = float(df["low"].min()), float(df["high"].max())
            for threshold in cov:
                cov[threshold].append(covered(clusters, lo, hi, threshold))
            counts.append(sum(1 for c in clusters if c.independence >= 3))
        print(f"{merge:>10.2f} | {st.median(cov[2]):>8.0f}% {st.median(cov[3]):>8.0f}%"
              f" {st.median(cov[4]):>8.0f}% | {st.median(counts):>5.0f}")


def controlled() -> None:
    """The sweep that set the floor: one detector, `min_independence` varied."""
    from market_lab.horizons import HORIZONS
    from market_lab.probabilities.measure import measure_setup
    from market_lab.strategies.setups.swing import stacked_level_reaction

    for name, ktype, lookback in (("swing", "daily", 730), ("intraday", "60min", 365)):
        horizon = HORIZONS[name]
        frames = _frames(ktype, lookback, 200)
        print(f"\n=== {name} ({len(frames)} tickers, {ktype}) ===")
        print(f"{'families':>9} {'max_tests':>10} | {'filled':>7} {'win%':>6} {'avg R':>8}")
        print("-" * 48)
        for independence in (1, 2, 3):
            for max_tests in (0, 2):
                results = []
                for df in frames.values():
                    try:
                        _, trades, _ = measure_setup(
                            df, compute_atr(df, window=horizon.atr_window),
                            "stacked_level_reaction", stacked_level_reaction.detect, horizon,
                            detect_kwargs={"min_independence": independence, "max_tests": max_tests},
                        )
                    except Exception:
                        continue
                    results += [t.r_multiple for t in trades if t.r_multiple is not None]
                if results:
                    wins = sum(1 for r in results if r > 0)
                    print(f"{independence:>9} {max_tests:>10} | {len(results):>7}"
                          f" {wins / len(results) * 100:>5.1f}% {sum(results) / len(results):>+8.3f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--census", action="store_true", help="M1: node parameters")
    parser.add_argument("--coverage", action="store_true", help="M3: what agreement is worth")
    parser.add_argument("--controlled", action="store_true", help="the min_independence sweep")
    args = parser.parse_args()

    if not any((args.census, args.coverage, args.controlled)):
        parser.error("pick at least one of --census, --coverage, --controlled")
    if args.census:
        census()
    if args.coverage:
        coverage()
    if args.controlled:
        controlled()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

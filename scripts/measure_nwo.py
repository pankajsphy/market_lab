"""Measure Zeiierman's Neural Weight Oscillator, condition by condition.

The script's signal dot is three conditions ANDed -- a crossover, an extreme
zone, and a "sweep" -- and the author's published description mentions only
the first. So the questions worth answering are not "does the indicator work"
but "which of its parts does anything":

    --gates     how often each gate is even closed (a gate that is always
                open is not a filter, whatever it is called)
    --ablate    the backtest, one condition removed at a time
    --training  what the adaptive layer actually moves, and whether the
                same date measured from two lookbacks agrees

Every figure quoted in `docs/neural_weight_oscillator.md` comes from here.
"""

from __future__ import annotations

import argparse
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.core.neural_weight_oscillator import _sweep_flags, compute_nwo  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.measure import measure_setup  # noqa: E402
from market_lab.strategies.setups.swing import nwo_reversal  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402


def _frames(horizon_key: str, limit: int | None = None) -> dict:
    horizon = HORIZONS[horizon_key]
    out = {}
    for entry in load_watchlist()[: limit or None]:
        try:
            df = get_ohlcv(entry.ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days)
            if df is not None and len(df) >= 200:
                out[entry.ticker] = df
        except Exception:
            pass
    return out


def gates(frames: dict) -> None:
    """How often is each gate actually closed?"""
    print("\n--- how often each gate is OPEN (a gate always open is not a filter) ---")
    print(f"{'gate':>26} {'median % of bars open':>24}")
    print("-" * 52)
    shares = {"literal sweep": [], "rolling sweep": [], "zone (osc<30 or >70)": []}
    for df in frames.values():
        try:
            bull_l, bear_l = _sweep_flags(df, "literal")
            bull_r, bear_r = _sweep_flags(df, "rolling")
            shares["literal sweep"].append(float((bull_l | bear_l).mean()) * 100)
            shares["rolling sweep"].append(float((bull_r | bear_r).mean()) * 100)
            result = compute_nwo(df, use_training=False)
            if result is not None:
                osc = result.oscillator.dropna()
                shares["zone (osc<30 or >70)"].append(
                    float(((osc < 30) | (osc > 70)).mean()) * 100
                )
        except Exception:
            continue
    for name, values in shares.items():
        if values:
            print(f"{name:>26} {st.median(values):>23.1f}%")


def training(frames: dict) -> None:
    """What the learned layer moves, and whether it is reproducible."""
    print("\n--- what the adaptive layer actually does ---")
    moves, maxes, disagreements, flips = [], [], [], []
    for df in frames.values():
        try:
            on = compute_nwo(df, use_training=True)
            off = compute_nwo(df, use_training=False)
            if on is None or off is None:
                continue
            delta = (on.oscillator - off.oscillator).abs().dropna()
            if not delta.empty:
                moves.append(float(delta.median()))
                maxes.append(float(delta.max()))
            flips.append(
                abs(int(on.bull_signal.sum() + on.bear_signal.sum())
                    - int(off.bull_signal.sum() + off.bear_signal.sum()))
            )
            # Same dates, two lookbacks: the path-dependence the source carries.
            late = compute_nwo(df.iloc[len(df) // 3 :], use_training=True)
            if late is not None:
                common = on.oscillator.reindex(late.oscillator.index).dropna()
                other = late.oscillator.reindex(common.index)
                gap = (common - other).abs().dropna()
                if not gap.empty:
                    disagreements.append(float(gap.median()))
        except Exception:
            continue

    if moves:
        print(f"  moves the oscillator line by a median of {st.median(moves):.2f} points,"
              f" max {max(maxes):.2f}")
        print(f"  (the line-blend path alone is capped at 7.5; the feature amplifiers"
              f" add up to 15 more)")
    if flips:
        print(f"  changes the signal count on a median of {st.median(flips):.0f} dots per ticker")
    if disagreements:
        print(f"\n  REPRODUCIBILITY: the same dates computed from a shorter frame differ by a")
        print(f"  median of {st.median(disagreements):.2f} oscillator points. With training on,")
        print(f"  the indicator's value depends on how much history was loaded.")


def ablate(frames: dict, horizon_key: str) -> None:
    horizon = HORIZONS[horizon_key]
    variants = [
        ("as shipped", {}),
        ("no zone gate", {"require_zone": False}),
        ("rolling sweep", {"sweep_mode": "rolling"}),
        ("no sweep gate", {"sweep_mode": "off"}),
        ("crossover only", {"require_zone": False, "sweep_mode": "off"}),
        ("training off", {"use_training": False}),
        ("nothing but the line", {"require_zone": False, "sweep_mode": "off", "use_training": False}),
    ]
    print(f"\n--- {horizon_key} ({len(frames)} tickers, {horizon.ktype}) ---")
    print(f"{'variant':>22} | {'filled':>7} {'win%':>6} {'avg R':>8}")
    print("-" * 50)
    for label, kwargs in variants:
        results = []
        for df in frames.values():
            try:
                _, trades, _ = measure_setup(
                    df, compute_atr(df, window=horizon.atr_window),
                    "nwo_reversal", nwo_reversal.detect, horizon, detect_kwargs=kwargs,
                )
            except Exception:
                continue
            results += [t.r_multiple for t in trades if t.r_multiple is not None]
        if results:
            wins = sum(1 for r in results if r > 0)
            print(f"{label:>22} | {len(results):>7} {wins / len(results) * 100:>5.1f}%"
                  f" {sum(results) / len(results):>+8.3f}", flush=True)
        else:
            print(f"{label:>22} | {0:>7} {'--':>6} {'--':>8}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--gates", action="store_true")
    ap.add_argument("--training", action="store_true")
    ap.add_argument("--ablate", action="store_true")
    ap.add_argument("--horizon", default="swing")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    if not any((args.gates, args.training, args.ablate)):
        ap.error("pick at least one of --gates, --training, --ablate")

    frames = _frames(args.horizon, args.limit)
    print(f"frames: {len(frames)} on {HORIZONS[args.horizon].ktype}")

    if args.gates:
        gates(frames)
    if args.training:
        training(frames)
    if args.ablate:
        ablate(frames, args.horizon)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

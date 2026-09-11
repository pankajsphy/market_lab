"""Re-measure Wave Analysis lesson 13's own open question.

The lesson names two timings and does not say which is better: *"Aggressive
traders enter while wave two is forming; conservative traders wait for price
to reclaim the wave one high before treating the count as confirmed."* This is
the sweep that answers it, and every figure quoted in
`docs/bigbeluga_wave_analysis_lessons.md` comes from here.

    python scripts/measure_wave_entries.py

Kept, like `verify_fvg_claim.py`, so a reader who doubts the numbers can
re-run them rather than take them on trust.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.measure import measure_setup  # noqa: E402
from market_lab.strategies.setups.swing import wave_entry  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402

KINDS = (("wave_two",), ("wave_four",), ("correction_c",),
         ("wave_two", "wave_four", "correction_c"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horizon", default="swing", help="swing | intraday")
    parser.add_argument("--ktype", default="daily")
    parser.add_argument("--lookback", type=int, default=730)
    args = parser.parse_args()

    horizon = HORIZONS[args.horizon]
    frames = {}
    for entry in load_watchlist():
        try:
            df = get_ohlcv(entry.ticker, ktype=args.ktype, lookback_days=args.lookback)
            if df is not None and len(df) >= 200:
                frames[entry.ticker] = df
        except Exception:
            pass
    print(f"frames: {len(frames)}\n")

    print(f"{'style':>11} {'kinds':>16} | {'filled':>7} {'win%':>6} {'avg R':>8}")
    print("-" * 56)
    for style in ("aggressive", "confirmed"):
        for kinds in KINDS:
            results = []
            for df in frames.values():
                try:
                    _, trades, _ = measure_setup(
                        df, compute_atr(df, window=horizon.atr_window),
                        "wave_entry", wave_entry.detect, horizon,
                        detect_kwargs={"style": style, "kinds": kinds},
                    )
                except Exception:
                    continue
                results += [t.r_multiple for t in trades if t.r_multiple is not None]
            label = "all three" if len(kinds) == 3 else kinds[0]
            if results:
                wins = sum(1 for r in results if r > 0)
                print(f"{style:>11} {label:>16} | {len(results):>7}"
                      f" {wins / len(results) * 100:>5.1f}% {sum(results) / len(results):>+8.3f}",
                      flush=True)
            else:
                print(f"{style:>11} {label:>16} | {0:>7} {'--':>6} {'--':>8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

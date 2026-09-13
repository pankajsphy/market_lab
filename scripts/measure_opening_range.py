"""Test Lesson 17's one testable claim: is a drifting break a fake-out?

*"The cleanest breakouts have real momentum behind them. A slow, drifting
break is often a fake-out."* That is a statement about how far past the edge
the breaking bar closes, so it can be swept. Every figure quoted in
`docs/opening_range.md` comes from here.

    python scripts/measure_opening_range.py

Kept, like `verify_fvg_claim.py`, so the numbers can be re-checked.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.core.opening_range import find_opening_range_breaks  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.measure import measure_setup  # noqa: E402
from market_lab.strategies.setups.intraday import opening_range_break_retest as orb  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horizon", default="intraday")
    args = parser.parse_args()

    horizon = HORIZONS[args.horizon]
    frames = {}
    for entry in load_watchlist():
        try:
            df = get_ohlcv(entry.ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days)
            if df is not None and len(df) >= 200:
                frames[entry.ticker] = df
        except Exception:
            pass
    print(f"frames: {len(frames)} on {horizon.ktype}\n")

    # How often a break drifts rather than drives, before any backtest.
    drift = decisive = failed_drift = failed_decisive = 0
    for df in frames.values():
        try:
            for brk in find_opening_range_breaks(df, atr=compute_atr(df), min_momentum_atr=0.10):
                if brk.decisive:
                    decisive += 1
                    failed_decisive += brk.failed
                else:
                    drift += 1
                    failed_drift += brk.failed
        except Exception:
            continue
    total = drift + decisive
    if total:
        print("--- do drifting breaks fail more often? ---")
        print(f"  decisive (>=0.10 ATR past the edge): {decisive:>5}"
              f"  failed {failed_decisive / decisive * 100:>5.1f}%" if decisive else "")
        print(f"  drifting (< 0.10 ATR past the edge): {drift:>5}"
              f"  failed {failed_drift / drift * 100:>5.1f}%" if drift else "")
        print(f"  drifting share of all breaks: {drift / total * 100:.0f}%\n")

    print("--- the setup, by momentum gate ---")
    print(f"{'min_momentum':>13} | {'filled':>7} {'win%':>6} {'avg R':>8}")
    print("-" * 42)
    for gate in (0.0, 0.05, 0.10, 0.20, 0.35):
        results = []
        for df in frames.values():
            try:
                _, trades, _ = measure_setup(
                    df, compute_atr(df, window=horizon.atr_window),
                    "opening_range_break_retest", orb.detect, horizon,
                    detect_kwargs={"min_momentum_atr": gate},
                )
            except Exception:
                continue
            results += [t.r_multiple for t in trades if t.r_multiple is not None]
        if results:
            wins = sum(1 for r in results if r > 0)
            print(f"{gate:>13.2f} | {len(results):>7} {wins / len(results) * 100:>5.1f}%"
                  f" {sum(results) / len(results):>+8.3f}", flush=True)
        else:
            print(f"{gate:>13.2f} | {0:>7} {'--':>6} {'--':>8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

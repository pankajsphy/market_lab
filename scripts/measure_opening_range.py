"""Test Lesson 17's one testable claim: is a drifting break a fake-out?

*"The cleanest breakouts have real momentum behind them. A slow, drifting
break is often a fake-out."* Every figure in `docs/opening_range.md` comes
from here, including the one that matters most: the claim is **false** on
this watchlist, and the measurement that appears to confirm it is an artifact.

**The control is the point of this script.** Grading a break by whether price
closed back inside the range couples the outcome to the predictor -- a bar
that closed 0.05 ATR past the edge is 0.05 ATR from re-entering, one that
closed 0.50 ATR past needs ten times that. So the same breaks are also graded
by a *fixed adverse move from the entry*, identical for every break. The
gradient exists under the first definition and vanishes under the second.

Any "X predicts failure" result where failure is a return to a level should be
checked this way before it is believed.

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
from market_lab.core.sessions import split_into_sessions  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.measure import measure_setup  # noqa: E402
from market_lab.strategies.setups.intraday import opening_range_break_retest as orb  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402


def _momentum_tables(frames: dict) -> None:
    """The naive grading, then the controlled one.

    Both run over the same breaks, so the difference between the two tables is
    the definition and nothing else.
    """
    import pandas as pd

    rows = []
    for df in frames.values():
        try:
            atr_series = compute_atr(df)
            sessions = {s.date: s.df for s in split_into_sessions(df)}
            for brk in find_opening_range_breaks(df, atr=atr_series):
                if brk.momentum_atr is None:
                    continue
                sdf = sessions.get(brk.date)
                if sdf is None:
                    continue
                rest = sdf.loc[sdf.index > brk.break_at]
                bar_atr = float(atr_series.loc[brk.break_at])
                if rest.empty or not (bar_atr == bar_atr and bar_atr > 0):
                    continue
                entry = float(sdf["close"].loc[brk.break_at])
                if brk.direction == "long":
                    adverse = (entry - float(rest["low"].min())) / bar_atr
                    favourable = (float(rest["high"].max()) - entry) / bar_atr
                else:
                    adverse = (float(rest["high"].max()) - entry) / bar_atr
                    favourable = (entry - float(rest["low"].min())) / bar_atr
                rows.append(dict(mom=brk.momentum_atr, inside=brk.failed,
                                 adverse=adverse, favourable=favourable))
        except Exception:
            continue

    if not rows:
        return
    d = pd.DataFrame(rows)
    d["band"] = pd.cut(d["mom"], [-1, 0.05, 0.10, 0.20, 0.40, 99],
                       labels=["<0.05", "0.05-0.10", "0.10-0.20", "0.20-0.40", ">0.40"])

    print(f"--- {len(d)} gradeable breaks ---\n")
    print("NAIVE: 'failed' = closed back inside the range."
          " Coupled to the predictor -- see the module docstring.")
    print(f"{'momentum':>11} {'n':>6} {'failed%':>9}")
    for band, g in d.groupby("band", observed=True):
        print(f"{str(band):>11} {len(g):>6} {g['inside'].mean() * 100:>8.1f}%")

    for threshold in (0.5, 1.0):
        print(f"\nCONTROLLED: {threshold} ATR adverse move from the break bar's close.")
        print(f"{'momentum':>11} {'n':>6} {'hit%':>9}")
        for band, g in d.groupby("band", observed=True):
            print(f"{str(band):>11} {len(g):>6} {(g['adverse'] >= threshold).mean() * 100:>8.1f}%")

    print("\nWhat a trader collects:")
    print(f"{'momentum':>11} {'n':>6} {'med fav':>9} {'med adv':>9} {'fav>adv%':>9}")
    for band, g in d.groupby("band", observed=True):
        print(f"{str(band):>11} {len(g):>6} {g['favourable'].median():>8.2f}"
              f" {g['adverse'].median():>8.2f} {(g['favourable'] > g['adverse']).mean() * 100:>8.1f}%")
    print()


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

    _momentum_tables(frames)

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

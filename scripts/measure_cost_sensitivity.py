"""What do trading costs do to the measured edges?

`vp_playbook/backtest/engine.py` has no cost model: no commission, no spread,
no slippage, fills assumed at the exact level price, and stops filled at
exactly the stop even on a gap. So every figure in `probabilities.db` is
gross. This script says what that is worth, in the only terms that matter --
how far the breakeven win rate moves, and which stored results still clear it.

**The arithmetic.** With a stop `S` and a target `T` and a round-trip cost `C`
in price units, a win pays `(T - C)/S` in R and a loss costs `(S + C)/S`.
Setting the expectation to zero gives

    breakeven win rate = (S + C) / (T + S)

which at the sweep's default 1:1 (`T = S`) is `(1 + c) / 2`, where `c = C/S`
is the round-trip cost expressed as a fraction of the stop distance. Because
the stop is `stop_atr_mult x ATR`, `c` is just cost-in-bps divided by the
ATR-as-a-percent-of-price -- so the whole question reduces to **how wide the
stop is relative to the cost**, and that is what differs between horizons.

    python scripts/measure_cost_sensitivity.py
"""

from __future__ import annotations

import argparse
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.db import ProbabilityDB  # noqa: E402
from market_lab.probabilities.matrix import rank_setups  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402

# Round-trip costs to show, in basis points of notional. The range spans a
# zero-commission broker on a liquid US large cap through a small ASX name
# where the spread alone is the cost.
COST_BPS = (2.0, 5.0, 10.0, 20.0)


def breakeven(cost_bps: float, atr_pct: float, stop_mult: float, target_mult: float) -> float:
    """The win rate that turns a profit, given a round-trip cost."""
    c = (cost_bps / 10_000.0) / (stop_mult * atr_pct)
    return (stop_mult + c * stop_mult) / (target_mult + stop_mult)


def median_atr_pct(horizon_key: str, limit: int | None) -> tuple[float, int]:
    """Median ATR as a fraction of price, over the sweep's own universe."""
    horizon = HORIZONS[horizon_key]
    tickers = [t.ticker for t in load_watchlist()]
    if limit:
        tickers = tickers[:limit]

    values = []
    for ticker in tickers:
        try:
            df = get_ohlcv(ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days)
            if df is None or len(df) < 60:
                continue
            series = compute_atr(df, window=horizon.atr_window) / df["close"]
            series = series.dropna()
            if not series.empty:
                values.append(float(series.median()))
        except Exception:
            continue
    return (st.median(values) if values else float("nan"), len(values))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="first N tickers only")
    args = parser.parse_args()

    db = ProbabilityDB()
    print(f"{'horizon':>9} {'ktype':>7} {'names':>6} {'median ATR%':>12}")
    print("-" * 40)
    atr_by_horizon = {}
    for key in ("swing", "intraday"):
        atr_pct, n = median_atr_pct(key, args.limit)
        atr_by_horizon[key] = atr_pct
        print(f"{key:>9} {HORIZONS[key].ktype:>7} {n:>6} {atr_pct * 100:>11.3f}%", flush=True)

    print("\nBreakeven win rate at 1:1 R (stop = 1 ATR), by round-trip cost:")
    header = "  ".join(f"{c:>5.0f}bp" for c in COST_BPS)
    print(f"{'horizon':>9}  {'gross':>6}  {header}")
    print("-" * (21 + 9 * len(COST_BPS)))
    for key, atr_pct in atr_by_horizon.items():
        cells = "  ".join(
            f"{breakeven(c, atr_pct, 1.0, 1.0) * 100:>6.1f}%" for c in COST_BPS
        )
        print(f"{key:>9}  {50.0:>5.1f}%  {cells}")

    print("\nMeasured results against those breakevens"
          " (pooled, best stored run per horizon):")
    for key in ("swing", "intraday"):
        best_run, best = None, None
        for run in db.list_runs():
            frame = db.load_run(run_date=run, horizon=key)
            if frame is None or frame.empty:
                continue
            if best is None or frame["setup"].nunique() > best["setup"].nunique():
                best, best_run = frame, run
        if best is None:
            continue

        ranked = rank_setups(best)
        atr_pct = atr_by_horizon[key]
        print(f"\n  --- {key} (run {best_run}, {best['setup'].nunique()} setups) ---")
        print(f"  {'setup':<28} {'n':>5} {'win':>6} {'lb':>6}   "
              + "  ".join(f"{c:>5.0f}bp" for c in COST_BPS))
        for setup, row in ranked.head(10).iterrows():
            marks = []
            for cost in COST_BPS:
                needed = breakeven(cost, atr_pct, 1.0, 1.0)
                # Judged on the Wilson lower bound, which is how this repo
                # ranks -- a raw rate over a thin sample is not evidence.
                marks.append("  pass" if row["win_rate_lb"] >= needed else "  fail")
            print(f"  {setup:<28} {int(row['entered']):>5} {row['win_rate']*100:>5.1f}%"
                  f" {row['win_rate_lb']*100:>5.1f}%   " + "  ".join(marks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

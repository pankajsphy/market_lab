"""Does an MSS behave differently from a plain ChoCH?

`core.market_structure_shift` adds a displacement test on top of a change of
character. That is a stricter label, and a stricter label is worth nothing
unless the population it selects behaves differently from the one it came
from -- the lesson this repo has already learned from divergence agreement
(no edge), the neural weight oscillator (a coin flip) and the wedge bias
(real but misattributed).

So this measures, per event, the forward move in the break's direction over
a fixed horizon, and reports MSS against non-MSS side by side with sample
sizes and a Wilson lower bound on the win rate. It is deliberately a script
and not a test: it needs live bars, and `tests/conftest.py` forbids those.

    uv run python scripts/measure_mss.py
    uv run python scripts/measure_mss.py --horizon 20 --limit 20
"""

from __future__ import annotations

import argparse
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.market_structure_shift import find_structure_shifts  # noqa: E402
from market_lab.data.router import get_ohlcv_with_timeout  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402

# Break-bar timestamp -> the level that was broken, filled per symbol as the
# shifts are walked so `forward_move` can price from the level.
_level_of: dict = {}


def wilson_lower_bound(wins: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = wins / n
    denominator = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - margin) / denominator


def forward_move(df, stamp, direction: str, horizon: int, *, reference: str) -> float | None:
    """Return over `horizon` bars, signed so positive always means the break
    was followed through on.

    **Two references, because the obvious one is biased.** Measured from the
    break bar's *close*, an MSS is handicapped by construction: its break bar
    is a large candle by definition, so that close already sits far into the
    move, while a drifting ChoCH's close barely moved. Measuring from the
    broken *level* instead puts both populations at the same starting price
    and is the fair comparison. Both are reported, because the gap between
    them is itself the finding.
    """
    index = df.index
    try:
        start = index.get_loc(stamp)
    except KeyError:
        return None
    if start + horizon >= len(df):
        return None
    entry = float(df["close"].iloc[start]) if reference == "close" else float(_level_of[stamp])
    later = float(df["close"].iloc[start + horizon])
    if not entry:
        return None
    move = (later - entry) / entry
    return move if direction == "bullish" else -move


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horizon", type=int, default=10, help="bars forward to measure")
    parser.add_argument("--limit", type=int, default=None, help="only the first N tickers")
    parser.add_argument("--lookback-days", type=int, default=730)
    args = parser.parse_args()

    tickers = [t.ticker for t in load_watchlist()][: args.limit]
    buckets = {r: {"MSS": [], "ChoCH only": []} for r in ("close", "level")}

    for symbol in tickers:
        try:
            df = get_ohlcv_with_timeout(symbol, ktype="daily",
                                        lookback_days=args.lookback_days, timeout_seconds=30)
        except Exception as exc:
            print(f"  ! {symbol}: {type(exc).__name__}", flush=True)
            continue
        if df is None or df.empty:
            continue
        df.columns = [str(c).lower() for c in df.columns]

        for shift in find_structure_shifts(df):
            _level_of[shift.date] = shift.price
            for reference in ("close", "level"):
                move = forward_move(df, shift.date, shift.direction, args.horizon,
                                    reference=reference)
                if move is None:
                    continue
                buckets[reference]["MSS" if shift.is_mss else "ChoCH only"].append(move)
        print(f"  {symbol:10} done", flush=True)

    for reference, groups in buckets.items():
        measured_from = ("the break bar's close (biased against MSS -- that bar is"
                         " large by definition)" if reference == "close"
                         else "the broken level (both populations start at the same price)")
        print(f"\nforward move {args.horizon} bars, measured from {measured_from}\n")
        print(f"{'population':<14}{'n':>6}{'win rate':>10}{'Wilson LB':>11}{'median':>9}{'mean':>9}")
        for name, group in groups.items():
            if not group:
                print(f"{name:<14}{0:>6}  (none)")
                continue
            wins = sum(1 for m in group if m > 0)
            print(f"{name:<14}{len(group):>6}{wins / len(group):>10.3f}"
                  f"{wilson_lower_bound(wins, len(group)):>11.3f}"
                  f"{statistics.median(group):>9.2%}{statistics.fmean(group):>9.2%}")

    print("\nA stricter label earns its name only if these rows differ by more"
          "\nthan their sample sizes allow. Read the Wilson bound, not the rate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

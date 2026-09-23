"""Does reading the VWAP band as a *rejection* beat reading it as an
*extension*?

`vwap_band_fade` fires when a bar closes outside the band. BigBeluga's
"Session VWAP Profile & Candle Delta" fires when a bar trades beyond the band
and closes back **inside** it. Same anchor, same level, opposite reading of
the same bar -- and the stored measurement of the first is not encouraging:
6,169 trades at 50.6%, Wilson lower bound 49.4%, where intraday needs 54.5%
to break even at 5bp (`docs/research_rigour.md`).

So the question is narrow and worth asking once: does the rejection reading
move the lower bound enough to matter, on a sample that survives being looked
at per ticker?

**Per-ticker medians are reported alongside the pooled rate deliberately.**
Pooling 50-odd tickers of two trades each into one number is what made
`smc_order_block` look like an 84% setup. A probe filter cuts the sample
hard, and a thin one must be visible rather than averaged away.

    python scripts/measure_vwap_band_fade_trigger.py
    python scripts/measure_vwap_band_fade_trigger.py --horizon scalp

Kept so the numbers can be re-checked.
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.indicators import atr as compute_atr  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.probabilities.measure import measure_setup, wilson_lower_bound  # noqa: E402
from market_lab.strategies.setups.intraday import vwap_band_fade  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402

# Each arm adds exactly one clause to the one before it, so a difference can
# be attributed to that clause rather than to the combination.
ARMS = [
    ("close_outside (stored default)", {}),
    ("failed_probe", {"trigger": "failed_probe"}),
    ("failed_probe +probe0.25", {"trigger": "failed_probe", "min_probe_atr_mult": 0.25}),
    ("failed_probe +probe0.25 +cool10",
     {"trigger": "failed_probe", "min_probe_atr_mult": 0.25, "cooldown_bars": 10}),
]

COST_LEVELS = (0.0, 5.0, 10.0)

# Below this many trades on a ticker, its rate is noise dressed as a result.
THIN_SAMPLE = 10


def _load_frames(horizon) -> dict:
    frames = {}
    for entry in load_watchlist():
        try:
            df = get_ohlcv(entry.ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days)
            if df is not None and len(df) >= 200:
                frames[entry.ticker] = df
        except Exception:
            pass
    return frames


def _run_arm(frames: dict, horizon, kwargs: dict, cost_bps: float) -> dict:
    """Measure one arm across every frame, keeping per-ticker counts."""
    pooled: list[float] = []
    per_ticker: list[int] = []
    for ticker, df in frames.items():
        try:
            _, trades, _ = measure_setup(
                df, compute_atr(df, window=horizon.atr_window),
                "vwap_band_fade", vwap_band_fade.detect, horizon,
                detect_kwargs=kwargs, cost_bps=cost_bps,
            )
        except Exception:
            continue
        # Net R when a cost was charged, gross otherwise -- `r_multiple_net`
        # is None at zero cost by design, so it cannot be mistaken for gross.
        rs = [
            (t.r_multiple_net if cost_bps else t.r_multiple)
            for t in trades
            if (t.r_multiple_net if cost_bps else t.r_multiple) is not None
        ]
        if rs:
            pooled += rs
            per_ticker.append(len(rs))

    if not pooled:
        return {}
    wins = sum(1 for r in pooled if r > 0)
    return {
        "n": len(pooled),
        "tickers": len(per_ticker),
        "median_per_ticker": statistics.median(per_ticker) if per_ticker else 0,
        "thin": sum(1 for c in per_ticker if c < THIN_SAMPLE),
        "win": wins / len(pooled) * 100,
        "lb": (wilson_lower_bound(wins, len(pooled)) or 0.0) * 100,
        "avg_r": sum(pooled) / len(pooled),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--horizon", default="intraday", choices=sorted(HORIZONS))
    args = parser.parse_args()

    horizon = HORIZONS[args.horizon]
    frames = _load_frames(horizon)
    print(f"frames: {len(frames)} on {horizon.ktype} ({args.horizon})\n")
    if not frames:
        print("no frames loaded")
        return 1

    # Intraday needs 54.5% at 5bp and 59.1% at 10bp to break even at 1:1.
    print(f"{'arm':34} {'cost':>5} {'n':>6} {'win%':>6} {'lb%':>6} {'avg R':>8}"
          f" {'med/tkr':>8} {'thin':>5}")
    print("-" * 92)
    for label, kwargs in ARMS:
        for cost in COST_LEVELS:
            stats = _run_arm(frames, horizon, kwargs, cost)
            if not stats:
                print(f"{label:34} {cost:>5.0f} {'--':>6}")
                continue
            print(
                f"{label:34} {cost:>5.0f} {stats['n']:>6} {stats['win']:>5.1f}%"
                f" {stats['lb']:>5.1f}% {stats['avg_r']:>+8.3f}"
                f" {stats['median_per_ticker']:>8.0f} {stats['thin']:>4}/{stats['tickers']}",
                flush=True,
            )
        print()

    print("Judge on lb%, not win%. A thin count means that many tickers")
    print(f"contributed fewer than {THIN_SAMPLE} trades and their rates are noise.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

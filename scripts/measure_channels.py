"""Do wedges break the way Lesson 18 says they do?

The lesson makes four claims that can be checked rather than repeated:

  * "Rising wedge ... often bearish (usually breaks down)" and the mirror for
    falling wedges. A clean binary with a 50% null.
  * "Wait for at least 3 touches before treating a line as reliable."
  * "The tighter the pattern gets, the more explosive the resolution."
  * "Breakouts typically produce a full measured move equal to the channel's
    height."

**Walk-forward, because a fitted trendline is hindsight otherwise.** The lines
rest on pivots including the pattern's most recent one, so a channel found on
the whole frame "predicts" breaks inside its own span. Here the pattern is
fitted on `df[:t]` only, and the break is looked for strictly after `t`.

    python scripts/measure_channels.py --claims
"""

from __future__ import annotations

import argparse
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.core.channels import find_channel, find_channel_break  # noqa: E402
from market_lab.data.router import get_ohlcv  # noqa: E402
from market_lab.horizons import HORIZONS  # noqa: E402
from market_lab.watchlist import load_watchlist  # noqa: E402


def _walk(df, *, step: int, min_touches: int) -> list[dict]:
    """Every pattern the chart would have shown, and what happened next."""
    seen, out = set(), []
    for t in range(200, len(df), step):
        window = df.iloc[:t]
        try:
            channel = find_channel(window, min_touches=min_touches)
        except Exception:
            continue
        if channel is None:
            continue

        # One record per distinct pattern, not per bar it was visible on.
        key = (channel.kind, channel.start_date, round(channel.support.slope, 6))
        if key in seen:
            continue
        seen.add(key)

        brk = find_channel_break(df, channel, after=df.index[t - 1])
        out.append(
            dict(
                kind=channel.kind,
                bias=channel.bias,
                touches=channel.touches,
                convergence=channel.convergence,
                height_atr=channel.height_atr,
                broke=None if brk is None else brk.direction,
                target_hit=None if brk is None else brk.target_hit,
                failed=None if brk is None else brk.failed,
                excursion=None if brk is None else brk.max_excursion_atr,
            )
        )
    return out


def claims(records: list[dict]) -> None:
    broken = [r for r in records if r["broke"]]
    print(f"\npatterns found: {len(records)}, of which {len(broken)} broke\n")

    print("--- what each pattern is, and which way it broke ---")
    print(f"{'pattern':>16} {'n':>5} {'broke up':>10} {'broke down':>12}")
    print("-" * 46)
    by_kind = defaultdict(list)
    for r in broken:
        by_kind[r["kind"]].append(r)
    for kind, rows in sorted(by_kind.items(), key=lambda kv: -len(kv[1])):
        ups = sum(1 for r in rows if r["broke"] == "up")
        print(f"{kind:>16} {len(rows):>5} {ups / len(rows) * 100:>9.1f}% {(1 - ups / len(rows)) * 100:>11.1f}%")

    print("\n--- the lesson's directional claim, against a 50% null ---")
    for kind, expected, wording in (
        ("rising_wedge", "down", '"often bearish (usually breaks down)"'),
        ("falling_wedge", "up", '"often bullish (usually breaks up)"'),
    ):
        rows = by_kind.get(kind, [])
        if not rows:
            print(f"  {kind}: none found")
            continue
        right = sum(1 for r in rows if r["broke"] == expected)
        print(f"  {kind:>14}: broke {expected:>4} on {right / len(rows) * 100:>5.1f}% of {len(rows)} -- {wording}")

    print("\n--- does the measured move get reached? ---")
    if broken:
        hit = sum(1 for r in broken if r["target_hit"])
        failed = sum(1 for r in broken if r["failed"])
        print(f"  target (a full channel height) reached: {hit / len(broken) * 100:.1f}% of {len(broken)} breaks")
        print(f"  break closed back inside within 10 bars: {failed / len(broken) * 100:.1f}%")

    print("\n--- 'the tighter the pattern, the more explosive the resolution' ---")
    tight = [r for r in broken if r["convergence"] > 0.3 and r["excursion"] is not None]
    loose = [r for r in broken if r["convergence"] <= 0.3 and r["excursion"] is not None]
    for label, rows in (("converging (wedge)", tight), ("parallel-ish (channel)", loose)):
        if rows:
            print(f"  {label:>24}: n={len(rows):>4} median excursion"
                  f" {st.median(r['excursion'] for r in rows):.2f} ATR")


def touches(frames: dict, step: int) -> None:
    print("\n--- 'wait for at least 3 touches' ---")
    print(f"{'min touches per line':>22} {'patterns':>10} {'broke':>8} {'target hit':>12} {'failed':>9}")
    print("-" * 66)
    for min_t in (2, 3, 4):
        records = []
        for df in frames.values():
            records += _walk(df, step=step, min_touches=min_t)
        broken = [r for r in records if r["broke"]]
        if not records:
            print(f"{min_t:>22} {0:>10}")
            continue
        hit = sum(1 for r in broken if r["target_hit"])
        failed = sum(1 for r in broken if r["failed"])
        print(f"{min_t:>22} {len(records):>10} {len(broken):>8}"
              f" {(hit / len(broken) * 100 if broken else 0):>11.1f}%"
              f" {(failed / len(broken) * 100 if broken else 0):>8.1f}%", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--claims", action="store_true")
    ap.add_argument("--touches", action="store_true")
    ap.add_argument("--horizon", default="swing")
    ap.add_argument("--step", type=int, default=10, help="bars between walk-forward fits")
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    if not (args.claims or args.touches):
        ap.error("pick --claims and/or --touches")

    horizon = HORIZONS[args.horizon]
    frames = {}
    for entry in load_watchlist()[: args.limit or None]:
        try:
            df = get_ohlcv(entry.ticker, ktype=horizon.ktype, lookback_days=horizon.lookback_days)
            if df is not None and len(df) >= 250:
                frames[entry.ticker] = df
        except Exception:
            pass
    print(f"frames: {len(frames)} on {horizon.ktype}")

    if args.claims:
        records = []
        for df in frames.values():
            records += _walk(df, step=args.step, min_touches=3)
        print(f"\npattern mix: {dict(Counter(r['kind'] for r in records))}")
        claims(records)
    if args.touches:
        touches(frames, args.step)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

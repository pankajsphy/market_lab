"""Measure the checkable claims in BigBeluga's SMC Course (Lessons 03, 05, 10, 11) on the watchlist.

    uv run python scripts/measure_smc_course.py                 # watchlist, daily (5y) + 4h (1y)
    uv run python scripts/measure_smc_course.py --limit 5 --frames daily
    uv run python scripts/measure_smc_course.py --out docs/smc_course_measured.md

What it measures, each with the course's own rules from `core.smc_course`:

1. Lesson 03 -- after a swing CHoCH, how often a BOS confirms it before a close
   back beyond the new protected level fails it ("a CHoCH is not a trend").
2. Lesson 11 -- among pullbacks that ended in a new swing BOS, how deep they went
   into the dealing range. Replicates the author's BTC 4h count (37 of 74 past 50%).
3. Lesson 10 -- what price did after a level was swept, broken out of, or broken
   out of and failed: the move over the next 5 and 10 bars, in ATR, signed in the
   direction each outcome is read to imply.
4. Lesson 05 -- the course's entry (wait for the inducement) against "Entry A"
   (buy the first pullback low), backtested with the course's structural stop and
   target and with the probability sweep's 1 ATR : 1 ATR.

Fetches each ticker once per frame and writes nothing but the report: no rows go
into probabilities.db. Repo convention applies to every rate: fewer than 10 is a
curiosity, and the Wilson lower bound is quoted beside the raw rate.
"""

from __future__ import annotations

import argparse
import sys
import warnings
from collections import defaultdict

import numpy as np
import pandas as pd

from market_lab.core import smc_course as smc
from market_lab.core.indicators import atr as compute_atr
from market_lab.data.router import get_ohlcv_with_timeout
from market_lab.horizons import HORIZONS, Horizon
from market_lab.probabilities.measure import measure_setup, wilson_lower_bound
from market_lab.strategies.setups.swing import smc_inducement_entry as entry
from market_lab.watchlist import load_watchlist

FRAMES = {
    # The course's own examples are 4h and daily. 5y of daily bars gives 20-bar
    # swings enough events to count; yfinance caps 4h (from 1h) at ~2 years.
    "daily": ("daily", 1825, HORIZONS["position"]),
    "4h": ("4h", 365, Horizon(key="4h", ktype="4h", lookback_days=365, max_wait_bars=30,
                              max_hold_bars=120, flat_at_session_close=False)),
}
FORWARD = (5, 10)


def _rate(k: int, n: int) -> str:
    if n == 0:
        return "n=0"
    lb = wilson_lower_bound(k, n)
    flag = " (curiosity)" if n < 10 else ""
    return f"{k}/{n} = {k / n:.0%} (Wilson LB {lb:.0%}){flag}"


# --------------------------------------------------------------- claim 1 (L03)

def choch_outcomes(swing: smc.Layer) -> dict:
    """For each swing CHoCH: confirmed by a BOS, failed back, or still open."""
    out = {"confirmed": 0, "failed": 0, "open": 0}
    ev = swing.events
    for k, e in enumerate(ev):
        if e.kind != "CHoCH":
            continue
        nxt = ev[k + 1] if k + 1 < len(ev) else None
        if nxt is None:
            out["open"] += 1
        elif nxt.kind == "BOS" and nxt.direction == e.direction:
            out["confirmed"] += 1
        else:
            out["failed"] += 1
    return out


# --------------------------------------------------------------- claim 2 (L11)

def pullback_depths(df: pd.DataFrame, swing: smc.Layer) -> list[float]:
    """Depth into the dealing range of each pullback that ended in a with-trend swing BOS.

    Between consecutive same-direction BOSs: the extreme after the first, the
    deepest retrace after that extreme before the second, as a share of
    extreme minus the protected level the first BOS set.
    """
    high, low = df["high"].to_numpy(float), df["low"].to_numpy(float)
    depths = []
    ev = swing.events
    for a, b in zip(ev, ev[1:]):
        if b.kind != "BOS" or a.direction != b.direction or a.kind not in ("BOS", "CHoCH", "CHoCH_failed"):
            continue
        s, t = a.bar, b.bar
        if t - s < 2:
            continue
        if a.direction == "up":
            k = s + int(np.argmax(high[s:t]))
            if k + 1 >= t:
                continue
            ext, deep = high[k], low[k + 1:t].min()
            span = ext - a.protected
        else:
            k = s + int(np.argmin(low[s:t]))
            if k + 1 >= t:
                continue
            ext, deep = low[k], high[k + 1:t].max()
            span = a.protected - ext
        if span > 0:
            depths.append(float(abs(ext - deep) / span))
    return depths


# --------------------------------------------------------------- claim 3 (L10)

def break_outcomes(df: pd.DataFrame, atr: pd.Series, lookback: int) -> dict[str, list[tuple[float, float]]]:
    """Signed forward moves (ATR) after each pivot level's first break, by outcome.

    Signed so positive means the direction the outcome is read to imply: a sweep
    or a failed breakout of a high implies down, a breakout of a high implies up
    (mirrored for lows). Measured from the bar the outcome became known: the
    sweep bar, the last acceptance bar, or the close back inside.
    """
    close = df["close"].to_numpy(float)
    a = atr.to_numpy(float)
    is_high, is_low = smc.pivot_masks(df, lookback)
    out: dict[str, list[tuple[float, float]]] = defaultdict(list)
    n = len(df)
    for i in range(n):
        for mask, side, price in ((is_high, "above", df["high"].iloc[i]), (is_low, "below", df["low"].iloc[i])):
            if not mask[i] or i + lookback + 1 >= n:
                continue
            r = smc.classify_break(df, float(price), side, i + lookback + 1)
            if r.kind in ("untouched", "pending"):
                continue
            known = {"sweep": r.bar, "breakout": r.bar + 2, "failed_breakout": r.back_bar}[r.kind]
            if known is None or known + max(FORWARD) >= n or not a[known] > 0:
                continue
            implied_up = (side == "above") == (r.kind == "breakout")
            sign = 1.0 if implied_up else -1.0
            moves = tuple(sign * (close[known + f] - close[known]) / a[known] for f in FORWARD)
            out[r.kind].append(moves)
    return out


# --------------------------------------------------------------- claim 4 (L05)

def entries(df, atr, horizon) -> dict:
    results = {}
    for name, fn in (("course entry (after inducement)", entry.detect),
                     ("Entry A (first pullback low)", entry.detect_first_pullback)):
        for rules, kw in (("structural", {"stop_fn": entry.structural_stop_fn, "target_fn": entry.structural_target_fn}),
                          ("1 ATR : 1 ATR", {})):
            m, _, _ = measure_setup(df, atr, name, fn, horizon, **kw)
            results[(name, rules)] = (m.entered, m.wins, m.losses, m.total_r or 0.0)
    return results


# ----------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tickers", default=None, help="comma-separated, overrides the watchlist")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--frames", default="daily,4h")
    p.add_argument("--out", default=None, help="write the markdown report here as well as stdout")
    p.add_argument("--timeout", type=float, default=30.0)
    args = p.parse_args(argv)

    tickers = ([t.strip() for t in args.tickers.split(",") if t.strip()] if args.tickers
               else [w.ticker for w in load_watchlist()])[: args.limit]
    frames = [f.strip() for f in args.frames.split(",") if f.strip()]

    report = ["# SMC Course claims, measured", "",
              f"Population: {len(tickers)} watchlist tickers. Rules: `core.smc_course` (20-bar swing, 3-bar"
              " internal, close-based). Generated by `scripts/measure_smc_course.py`.", ""]
    for frame in frames:
        ktype, days, horizon = FRAMES[frame]
        choch = {"confirmed": 0, "failed": 0, "open": 0}
        depths: list[float] = []
        breaks = {lb: defaultdict(list) for lb in (smc.SWING_LOOKBACK, smc.INTERNAL_LOOKBACK)}
        setup = defaultdict(lambda: [0, 0, 0, 0.0])
        used, failed = 0, []
        for ticker in tickers:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    df = get_ohlcv_with_timeout(ticker, ktype=ktype, lookback_days=days, timeout_seconds=args.timeout)
            except Exception as exc:
                failed.append(f"{ticker} ({type(exc).__name__})")
                continue
            if df is None or len(df) < 120:
                failed.append(f"{ticker} (too few bars)")
                continue
            df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
            atr = compute_atr(df, window=14)
            swing = smc.run_layer(df, smc.SWING_LOOKBACK, "swing")
            for k, v in choch_outcomes(swing).items():
                choch[k] += v
            depths += pullback_depths(df, swing)
            for lb in breaks:
                for kind, moves in break_outcomes(df, atr, lb).items():
                    breaks[lb][kind] += moves
            for key, (n, w, lo, r) in entries(df, atr, horizon).items():
                s = setup[key]
                s[0] += n; s[1] += w; s[2] += lo; s[3] += r
            used += 1
            print(f"{frame:5} {ticker:10} {len(df):5} bars, {len(swing.events)} swing events", file=sys.stderr)

        report += [f"## {frame} bars ({used} tickers measured)", ""]
        if failed:
            report += [f"Skipped: {', '.join(failed)}", ""]

        settled = choch["confirmed"] + choch["failed"]
        report += ["### Lesson 03: is a CHoCH a trend?", "",
                   f"Swing CHoCHs confirmed by a BOS before failing back: {_rate(choch['confirmed'], settled)};"
                   f" {choch['open']} still open.", ""]

        d = np.array(depths)
        if len(d):
            report += ["### Lesson 11: how deep pullbacks went before the trend continued", "",
                       f"{len(d)} pullbacks that ended in a with-trend swing BOS. Past 50% of the dealing range:"
                       f" {_rate(int((d > 0.5).sum()), len(d))}. Deepest 30% (>= 70%): {int((d >= 0.7).sum())};"
                       f" shallowest 30% (<= 30%): {int((d <= 0.3).sum())}. Median depth {np.median(d):.0%}."
                       " (Author, BTC 4h: 37 of 74 past 50%, 21 deep, 13 shallow.)", ""]

        report += ["### Lesson 10: sweep, breakout, failed breakout -- what came next", "",
                   "Signed so a positive move is the direction the outcome is read to imply (sweep or failed"
                   " breakout of a high: down; breakout of a high: up). ATR at the bar the outcome was known.", "",
                   "| Levels | Outcome | n | Mean move, 5 bars | Implied direction held, 5 bars | Mean move, 10 bars |"
                   " Implied direction held, 10 bars |", "|---|---|---|---|---|---|---|"]
        for lb, kinds in breaks.items():
            for kind in ("sweep", "breakout", "failed_breakout"):
                m = np.array(kinds.get(kind, []))
                if not len(m):
                    continue
                cells = []
                for j in range(len(FORWARD)):
                    cells += [f"{m[:, j].mean():+.2f} ATR", _rate(int((m[:, j] > 0).sum()), len(m))]
                name = "swing (20-bar)" if lb == smc.SWING_LOOKBACK else "internal (3-bar)"
                report.append(f"| {name} | {kind.replace('_', ' ')} | {len(m)} | " + " | ".join(cells) + " |")
        report.append("")

        report += ["### Lesson 05: wait for the inducement, or buy the first pullback low?", "",
                   f"Backtested with `probabilities.measure` ({horizon.max_wait_bars}-bar wait,"
                   f" {horizon.max_hold_bars}-bar hold).", "",
                   "| Entry | Stop/target | Entered | Win rate | Avg R |", "|---|---|---|---|---|"]
        for (name, rules), (n, w, lo, r) in setup.items():
            report.append(f"| {name} | {rules} | {n} | {_rate(w, w + lo)} | {r / n:+.2f}R |" if n else
                          f"| {name} | {rules} | 0 | n=0 | -- |")
        report.append("")

    text = "\n".join(report)
    print(text)
    if args.out:
        with open(args.out, "w") as fh:
            fh.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

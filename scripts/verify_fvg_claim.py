"""Verify Trader Dale's Fair Value Gap + Volume Profile confluence claim:
that a trade level wins far more often when a Fair Value Gap's starting
edge lines up with a core setup's heavy-volume level (Volume Accumulation /
Trend / Rejection, each already priced at a Volume Profile POC) than when
it doesn't.

For every OHLCV CSV in `data/` (produced by `scripts/fetch_klines.py`):
  1. detect the three core setups (`scanner.run_setups`) and Fair Value Gaps
     (`setups.fair_value_gap.detect`);
  2. tag core levels with `"fair_value_gap"` wherever they agree in price
     and direction (`setups.price_action.add_confluences`) -- this *is*
     "the heavy-volume zone's start aligns with the FVG's start";
  3. backtest the confluence-tagged levels separately from the untagged
     ones (`backtest.engine.simulate_trades` + `backtest.report.summarize`)
     and compare win rate / avg R-multiple between the two groups.

Usage:
    python scripts/verify_fvg_claim.py [csv_path ...]
    (defaults to every data/US_*_*.csv present)
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from market_lab.core.indicators import atr as compute_atr

from market_lab.strategies.vp_playbook.backtest.engine import Trade, simulate_trades
from market_lab.strategies.vp_playbook.backtest.report import BacktestReport, summarize
from market_lab.scanning.io import load_ohlcv_csv
from market_lab.scanning.scanner import run_setups
from market_lab.strategies.vp_playbook.setups import fair_value_gap, price_action

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Shrink the ATR/swing lookback for shorter intraday histories so the core
# setups still get enough warm-up bars to fire at all.
ATR_WINDOW_BY_SUFFIX = {"daily": 14, "1h": 14, "30min": 10, "15min": 10}


def _atr_window_for(path: Path) -> int:
    for suffix, window in ATR_WINDOW_BY_SUFFIX.items():
        if path.stem.endswith(f"_{suffix}"):
            return window
    return 14


def analyze(path: Path) -> dict:
    df = load_ohlcv_csv(path)
    atr = compute_atr(df, window=_atr_window_for(path))

    core_levels = run_setups(df, atr)
    fvg_levels = fair_value_gap.detect(df, atr)

    # ATR-relative tolerance -- AAPL and NVDA trade at very different
    # absolute price levels, so a fixed dollar tolerance wouldn't be fair
    # to both.
    tolerance = 0.25 * atr.median()
    tagged = price_action.add_confluences(core_levels, fvg_levels, price_tolerance=tolerance)

    with_fvg = [lv for lv in tagged if "fair_value_gap" in lv.confluences]
    without_fvg = [lv for lv in tagged if "fair_value_gap" not in lv.confluences]

    return {
        "path": path,
        "n_core": len(core_levels),
        "n_fvg": len(fvg_levels),
        "with_trades": simulate_trades(df, with_fvg, atr),
        "without_trades": simulate_trades(df, without_fvg, atr),
    }


def _fmt(r: BacktestReport) -> str:
    wr = f"{r.win_rate:.1%}" if r.win_rate is not None else "n/a"
    avg_r = f"{r.avg_r_multiple:+.2f}R" if r.avg_r_multiple is not None else "n/a"
    return f"n={r.entered_trades:<3} win={wr:<6} avgR={avg_r:<8} totalR={r.total_r_multiple:+.2f}"


def _combine(trade_lists: list[list[Trade]]) -> BacktestReport:
    combined: list[Trade] = []
    for trades in trade_lists:
        combined.extend(trades)
    return summarize(combined)


def _timeframe_of(path: Path) -> str:
    """The `<tf>` in `US_<SYMBOL>_<tf>.csv`, e.g. 'daily', '1h', '30min', '15min'."""
    return path.stem.rsplit("_", 1)[-1]


def _edge_r(report: BacktestReport) -> float:
    """`avg_r_multiple`, treated as -infinity when there's no data -- so an
    empty group never looks like the best (or a tied) timeframe."""
    return report.avg_r_multiple if report.avg_r_multiple is not None else float("-inf")


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    paths = [Path(p) for p in argv] if argv else sorted(DATA_DIR.glob("US_*_*.csv"))
    if not paths:
        raise SystemExit(f"no CSVs found in {DATA_DIR} -- run scripts/fetch_klines.py first")

    results = [analyze(p) for p in paths]

    header = f"{'file':<24} {'core':>5} {'fvg':>4}  {'with FVG confluence':<32} {'without':<32}"
    print(header)
    print("-" * len(header))
    for r in results:
        with_r = summarize(r["with_trades"])
        without_r = summarize(r["without_trades"])
        print(
            f"{r['path'].name:<24} {r['n_core']:>5} {r['n_fvg']:>4}  {_fmt(with_r):<32} {_fmt(without_r):<32}"
        )

    print("-" * len(header))
    agg_with = _combine([r["with_trades"] for r in results])
    agg_without = _combine([r["without_trades"] for r in results])
    print(f"{'AGGREGATE (all files)':<24} {'':>5} {'':>4}  {_fmt(agg_with):<32} {_fmt(agg_without):<32}")

    print()
    verdict = (
        "SUPPORTS the claim"
        if (agg_with.win_rate or 0) > (agg_without.win_rate or 0)
        and (agg_with.avg_r_multiple or 0) > (agg_without.avg_r_multiple or 0)
        else "does NOT clearly support the claim"
    )
    print(f"Verdict: FVG-confluence trades {verdict} vs. non-confluence core-setup trades on this data.")

    # -- Per-timeframe breakdown: which bar size actually works best, across
    # every symbol at once, for confluence trades, non-confluence trades,
    # and all core-setup trades combined (confluence status ignored) --
    # since a timeframe could win on one slice and lose on another.
    tf_order = {"daily": 0, "1h": 1, "30min": 2, "15min": 3}
    timeframes = sorted({_timeframe_of(r["path"]) for r in results}, key=lambda tf: tf_order.get(tf, 99))
    print()
    print("Per-timeframe breakdown (all symbols combined):")
    tf_header = f"{'timeframe':<10} {'with FVG confluence':<32} {'without':<32} {'all core-setup trades':<32}"
    print(tf_header)
    print("-" * len(tf_header))
    tf_reports = {}
    for tf in timeframes:
        rows = [r for r in results if _timeframe_of(r["path"]) == tf]
        with_r = _combine([r["with_trades"] for r in rows])
        without_r = _combine([r["without_trades"] for r in rows])
        all_r = _combine([r["with_trades"] + r["without_trades"] for r in rows])
        tf_reports[tf] = {"with": with_r, "without": without_r, "all": all_r}
        print(f"{tf:<10} {_fmt(with_r):<32} {_fmt(without_r):<32} {_fmt(all_r):<32}")

    best_overall = max(timeframes, key=lambda tf: _edge_r(tf_reports[tf]["all"]))
    best_confluence = max(timeframes, key=lambda tf: _edge_r(tf_reports[tf]["with"]))
    print()
    print(f"Best timeframe overall (all core-setup trades, avg R): {best_overall}")
    print(f"Best timeframe for FVG-confluence trades specifically (avg R): {best_confluence}")
    n_symbols = len({p.stem.split("_")[1] for p in paths})
    print(
        f"Note: {n_symbols} symbols across 4 timeframes (see per-file lookback in each "
        "fetch_klines.py run). Timeframes with few core-setup detections (1h, 30min) "
        "are still a modest sample -- treat those buckets as directional, not "
        "statistically powered. Also note this playbook (and Dale's own book) was built "
        "around forex; equities intraday volume/structure can behave differently."
    )


if __name__ == "__main__":
    main()

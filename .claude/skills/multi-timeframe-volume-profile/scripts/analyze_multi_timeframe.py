"""Volume Profile + price-action analysis for any ticker across the 5
timeframes fetched by fetch_multi_timeframe.py.

Rewritten (Phase 6 of the finance/moomoo_claude_demo/vp_playbook ->
market_lab consolidation) to call the canonical library instead of the
from-scratch Volume Profile/swing/FVG/backtest code this skill originally
carried -- that duplication existed only because `market_lab` wasn't
installable from this skill's environment before the consolidation.

For each CSV in <data-dir>/:
  - Volume Profile over the whole window: POC / Value Area (70%) / shape
    (D / P / b / thin) -- market_lab.core.volume_profile.compute_volume_profile
    + market_lab.scanning.profile_shapes.classify_profile_shape.
  - Price action: swing highs/lows -- market_lab.core.structure.find_swings
    (a trend-bias read off the last two swings of each type is this script's
    own lightweight interpretation, not core detection logic).
  - Unfilled 3-candle Fair Value Gaps -- market_lab.core.pd_array.find_fair_value_gaps.
  - A candlestick chart annotated with POC/VA and swing points.
  - A quick backtest: every big-enough FVG traded from its starting edge via
    market_lab.strategies.vp_playbook.setups.fair_value_gap.detect, split by
    whether its entry level falls inside the timeframe's own Value Area, run
    through market_lab.strategies.vp_playbook.backtest.engine.simulate_trades
    + report.summarize.

Usage:
    python analyze_multi_timeframe.py AAPL
    python analyze_multi_timeframe.py KCN.AX --data-dir outputs/multi_timeframe_analysis/KCN_AX/data
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from market_lab.core.indicators import atr as compute_atr
from market_lab.core.pd_array import FairValueGap, find_fair_value_gaps
from market_lab.core.structure import SwingPoint, find_swings
from market_lab.core.volume_profile import VolumeProfile, compute_volume_profile
from market_lab.scanning.profile_shapes import classify_profile_shape
from market_lab.strategies.vp_playbook.backtest.engine import simulate_trades
from market_lab.strategies.vp_playbook.backtest.report import BacktestReport, summarize
from market_lab.strategies.vp_playbook.setups import fair_value_gap

LABELS_IN_ORDER = ["4h_2mo", "1h_1mo", "30min_2wk", "15min_1wk", "5min_2d"]


def trend_bias(swings: list[SwingPoint]) -> str:
    """Lightweight, script-local read off the last two swings of each type --
    not core structure analysis (see `market_lab.core.structure.current_bias`
    for the real BOS/ChoCH-based trend read, which needs `analyze_structure`'s
    labeled events rather than bare swings).
    """
    highs = [s for s in swings if s.type == "H"]
    lows = [s for s in swings if s.type == "L"]
    if len(highs) < 2 or len(lows) < 2:
        return "not enough swings"
    higher_highs = highs[-1].price > highs[-2].price
    higher_lows = lows[-1].price > lows[-2].price
    if higher_highs and higher_lows:
        return "uptrend (higher highs + higher lows)"
    if not higher_highs and not higher_lows:
        return "downtrend (lower highs + lower lows)"
    return "ranging / mixed structure"


def _fmt_backtest(r: BacktestReport) -> str:
    wr = f"{r.win_rate:.0%}" if r.win_rate is not None else "n/a"
    avg_r = f"{r.avg_r_multiple:+.2f}R" if r.avg_r_multiple is not None else "n/a"
    return f"n={r.entered_trades:<3} win={wr:<5} avgR={avg_r:<8} totalR={r.total_r_multiple:+.2f}"


def analyze_one(symbol: str, data_dir: Path, chart_dir: Path, label: str) -> dict:
    df = pd.read_csv(data_dir / f"{label}.csv", index_col=0, parse_dates=True)
    df.columns = [c.lower() for c in df.columns]

    profile = compute_volume_profile(df)
    swings = find_swings(df, lookback=3)
    all_fvgs = find_fair_value_gaps(df, max_gaps_per_side=len(df))
    unfilled_fvgs = [g for g in all_fvgs if not g.filled]

    atr = compute_atr(df, window=min(14, max(2, len(df) // 5)))
    fvg_levels = fair_value_gap.detect(df, atr)
    tolerance = 0.25 * atr.median() if profile else 0.0
    with_confluence = [
        lv for lv in fvg_levels if profile and (profile.val - tolerance) <= lv.price <= (profile.vah + tolerance)
    ]
    without_confluence = [lv for lv in fvg_levels if lv not in with_confluence]
    bt_with = summarize(simulate_trades(df, with_confluence, atr))
    bt_without = summarize(simulate_trades(df, without_confluence, atr))

    last_close = float(df["close"].iloc[-1])
    shape = classify_profile_shape(profile).shape if profile else "n/a"
    poc_position = None
    if profile:
        if last_close > profile.vah:
            poc_position = "above value area"
        elif last_close < profile.val:
            poc_position = "below value area"
        else:
            poc_position = "inside value area"

    print(f"\n=== {symbol} -- {label} ({len(df)} bars, {df.index[0]} -> {df.index[-1]}) ===")
    print(f"Last close: {last_close:.4f}")
    if profile:
        print(f"POC: {profile.poc_price:.4f}  VAL: {profile.val:.4f}  VAH: {profile.vah:.4f}  shape: {shape}")
        print(f"Price is currently {poc_position} (VAL {profile.val:.4f} - VAH {profile.vah:.4f})")
    else:
        print("Volume Profile: not enough range/volume to compute.")
    print(f"Trend bias (swings): {trend_bias(swings)}  [{len(swings)} swings]")
    print(f"Unfilled Fair Value Gaps: {len(unfilled_fvgs)}")
    for g in unfilled_fvgs[-5:]:
        print(f"    {g.type:<8} {g.bottom:.4f} - {g.top:.4f}  (formed {g.formed_at})")

    print("Backtest -- FVG entries, 1:1 ATR stop/target:")
    print(f"    with volume-profile confluence:    {_fmt_backtest(bt_with)}")
    print(f"    without volume-profile confluence: {_fmt_backtest(bt_without)}")

    plot_chart(symbol, label, df, profile, swings, unfilled_fvgs, chart_dir)

    return {
        "label": label, "n_bars": len(df), "last_close": last_close,
        "profile": profile, "shape": shape, "poc_position": poc_position,
        "trend": trend_bias(swings), "n_unfilled_fvgs": len(unfilled_fvgs),
        "bt_with": bt_with, "bt_without": bt_without,
    }


def plot_chart(
    symbol: str, label: str, df: pd.DataFrame, profile: VolumeProfile | None,
    swings: list[SwingPoint], unfilled_fvgs: list[FairValueGap], chart_dir: Path,
) -> None:
    fig, axes = mpf.plot(
        df[["open", "high", "low", "close", "volume"]],
        type="candle", volume=True, style="yahoo",
        title=f"{symbol} -- {label}", returnfig=True,
    )
    ax = axes[0]

    if profile:
        ax.axhline(profile.poc_price, color="#b8860b", linestyle="--", linewidth=1.2, alpha=0.9, zorder=3)
        ax.axhspan(profile.val, profile.vah, color="#b8860b", alpha=0.08, zorder=0)
        ax.text(
            0.995, profile.poc_price, " POC", color="#b8860b", fontsize=7, ha="right", va="bottom",
            transform=ax.get_yaxis_transform(),
        )

    for s in swings:
        color = "#d73027" if s.type == "H" else "#1a9850"
        marker = "v" if s.type == "H" else "^"
        pos = df.index.get_loc(s.date)
        ax.scatter(pos, s.price, color=color, marker=marker, s=25, zorder=4)

    for g in unfilled_fvgs:
        color = "tab:green" if g.type == "bullish" else "tab:red"
        start_pos = df.index.get_loc(g.formed_at)
        ax.fill_betweenx([g.bottom, g.top], start_pos - 1, len(df) - 1, color=color, alpha=0.15, zorder=0, linewidth=0)

    chart_dir.mkdir(parents=True, exist_ok=True)
    out_path = chart_dir / f"{label}.png"
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
    print(f"chart -> {out_path}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Volume Profile + price-action analysis across 5 timeframes.")
    parser.add_argument("symbol", help="e.g. AAPL, KCN.AX -- used for chart titles and default paths")
    parser.add_argument("--data-dir", default=None, help="dir containing the 5 CSVs (default: outputs/multi_timeframe_analysis/<SYMBOL>/data)")
    parser.add_argument("--chart-dir", default=None, help="dir to save charts to (default: outputs/multi_timeframe_analysis/<SYMBOL>/charts)")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[4]
    base = repo_root / "outputs" / "multi_timeframe_analysis" / args.symbol.replace(".", "_")
    data_dir = Path(args.data_dir) if args.data_dir else base / "data"
    chart_dir = Path(args.chart_dir) if args.chart_dir else base / "charts"

    results = [analyze_one(args.symbol, data_dir, chart_dir, label) for label in LABELS_IN_ORDER]

    print(f"\n=== {args.symbol}: summary across timeframes ===")
    header = f"{'timeframe':<12} {'last close':>10} {'POC':>10} {'VAL':>10} {'VAH':>10} {'shape':<22} {'position':<20} {'trend':<38} {'FVGs':>5}"
    print(header)
    print("-" * len(header))
    for r in results:
        p = r["profile"]
        poc_s = f"{p.poc_price:.3f}" if p else "n/a"
        val_s = f"{p.val:.3f}" if p else "n/a"
        vah_s = f"{p.vah:.3f}" if p else "n/a"
        print(
            f"{r['label']:<12} {r['last_close']:>10.3f} {poc_s:>10} {val_s:>10} {vah_s:>10} "
            f"{r['shape']:<22} {str(r['poc_position']):<20} {r['trend']:<38} {r['n_unfilled_fvgs']:>5}"
        )

    print(f"\n=== {args.symbol}: backtest summary (FVG entries, 1:1 ATR stop/target) ===")
    bt_header = f"{'timeframe':<12} {'with confluence':<32} {'without confluence':<32}"
    print(bt_header)
    print("-" * len(bt_header))
    agg_with, agg_without = [], []
    for r in results:
        print(f"{r['label']:<12} {_fmt_backtest(r['bt_with']):<32} {_fmt_backtest(r['bt_without']):<32}")
        agg_with.append(r["bt_with"])
        agg_without.append(r["bt_without"])

    def _combine(summaries: list[BacktestReport]) -> str:
        n_entered = sum(s.entered_trades for s in summaries)
        total_r = sum(s.total_r_multiple for s in summaries)
        weighted_wins = sum((s.win_rate or 0) * s.entered_trades for s in summaries)
        win_rate = (weighted_wins / n_entered) if n_entered else None
        avg_r = (total_r / n_entered) if n_entered else None
        wr = f"{win_rate:.0%}" if win_rate is not None else "n/a"
        ar = f"{avg_r:+.2f}R" if avg_r is not None else "n/a"
        return f"n={n_entered:<3} win={wr:<5} avgR={ar:<8} totalR={total_r:+.2f}"

    print("-" * len(bt_header))
    print(f"{'AGGREGATE':<12} {_combine(agg_with):<32} {_combine(agg_without):<32}")
    print(
        "\nNote: single-ticker, single-run sample sizes here are small -- treat this as "
        "a quick directional check, not a statistically powered backtest. For a real "
        "test of the confluence claim, see market_lab's own cross-symbol study "
        "(scripts/verify_fvg_claim.py, 12 tickers x 4 timeframes)."
    )


if __name__ == "__main__":
    main()

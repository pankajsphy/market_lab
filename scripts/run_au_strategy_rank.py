"""Rank the generic strategy family's top performers per AU ticker.

One-off research script (not library code -- it runs live network-backed
backtests via yfinance, so it must never execute as a side effect of just
importing the market_lab.asx package). Moved from finance/asx/ during the
Phase 4 consolidation, wrapped in a main() + __name__ guard (the original
had none -- it ran its whole backtest sweep at import time), and its output
path fixed to this repo's own gitignored scripts/outputs/ convention instead
of a hardcoded path into the old finance/ repo.

Usage:
    python scripts/run_au_strategy_rank.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from market_lab.strategies.core import BacktestConfig, BacktestEngine
from market_lab.strategies.generic import (
    DoubleBollingerConfig,
    DoubleBollingerStrategy,
    FVGDayTradeConfig,
    FVGDayTradeStrategy,
    FVGScalpingConfig,
    FVGScalpingStrategy,
    OpeningBoxConfig,
    OpeningBoxStrategy,
    QuickFlipScalperConfig,
    QuickFlipScalperStrategy,
)

ASX_TICKERS = ["PDN.AX", "BHP.AX", "CBA.AX", "NAB.AX", "4DX.AX", "LTR.AX", "ZIP.AX", "WTC.AX"]

OUT_PATH = Path(__file__).resolve().parent / "outputs" / "au_strategy_leaderboard.csv"


def _build_runs():
    return [
        {
            "name": "Opening Box",
            "engine": BacktestEngine(
                BacktestConfig(symbols=ASX_TICKERS, start_date="2026-05-01", end_date="2026-06-25", interval="5m")
            ),
            "strategy": OpeningBoxStrategy(
                OpeningBoxConfig(
                    take_profit_multiple=2.0,
                    wick_ratio_threshold=0.5,
                    close_distance_pct=0.10,
                    post_box_window_minutes=120,
                    stop_loss_at_box=True,
                )
            ),
        },
        {
            "name": "Double Bollinger",
            "engine": BacktestEngine(
                BacktestConfig(symbols=ASX_TICKERS, start_date="2024-01-01", end_date="2026-06-25", interval="1d")
            ),
            "strategy": DoubleBollingerStrategy(
                DoubleBollingerConfig(
                    take_profit_multiple=2.0,
                    bb1_period=20,
                    bb1_std=2.0,
                    bb2_period=4,
                    bb2_std=4.0,
                    swing_lookback=20,
                    touch_tolerance=0.01,
                )
            ),
        },
        {
            "name": "Quick Flip Scalper",
            "engine": BacktestEngine(
                BacktestConfig(
                    symbols=ASX_TICKERS,
                    start_date="2026-05-26",
                    end_date="2026-06-25",
                    interval="5m",
                    timezone="Australia/Sydney",
                )
            ),
            "strategy": QuickFlipScalperStrategy(
                QuickFlipScalperConfig(atr_lookback=14, manipulation_threshold=0.25, take_profit_multiple=2.0)
            ),
        },
        {
            "name": "FVG Scalping",
            "engine": BacktestEngine(
                BacktestConfig(
                    symbols=ASX_TICKERS,
                    start_date="2026-06-18",
                    end_date="2026-06-25",
                    interval="1m",
                    timezone="Australia/Sydney",
                )
            ),
            "strategy": FVGScalpingStrategy(FVGScalpingConfig(tick_size=0.01, risk_reward=3.0)),
        },
        {
            "name": "FVG Day Trade",
            "engine": BacktestEngine(
                BacktestConfig(
                    symbols=ASX_TICKERS,
                    start_date="2026-05-10",
                    end_date="2026-06-25",
                    interval="5m",
                    timezone="Australia/Sydney",
                )
            ),
            "strategy": FVGDayTradeStrategy(FVGDayTradeConfig(tick_size=0.01, risk_reward=2.0)),
        },
    ]


def main() -> None:
    rows = []
    for run in _build_runs():
        name = run["name"]
        print(f"Running {name}...")
        result = run["engine"].run(run["strategy"])
        for sym in ASX_TICKERS:
            m = result.symbol_metrics.get(sym, {}) if result.symbol_metrics else {}
            rows.append(
                {
                    "symbol": sym,
                    "strategy": name,
                    "n_trades": float(m.get("n_trades", 0) or 0),
                    "total_pnl": float(m.get("total_pnl", 0.0) or 0.0),
                    "win_rate": float(m.get("win_rate", 0.0) or 0.0),
                    "profit_factor": float(m.get("profit_factor", 0.0) or 0.0),
                    "max_drawdown": float(m.get("max_drawdown", 0.0) or 0.0),
                }
            )

    perf = pd.DataFrame(rows)
    perf_sorted = perf.sort_values(
        by=["symbol", "total_pnl", "profit_factor", "win_rate", "n_trades"],
        ascending=[True, False, False, False, False],
    )
    top3 = perf_sorted.groupby("symbol", as_index=False).head(3).copy()

    print("\n=== TOP 3 STRATEGIES PER AU TICKER ===")
    for sym in ASX_TICKERS:
        sub = top3[top3["symbol"] == sym]
        print(f"\n{sym}")
        for i, (_, r) in enumerate(sub.iterrows(), start=1):
            print(
                f"  {i}. {r['strategy']} | pnl={r['total_pnl']:.4f} | pf={r['profit_factor']:.3f} | "
                f"win_rate={r['win_rate']:.1f}% | trades={int(r['n_trades'])} | mdd={r['max_drawdown']:.4f}"
            )

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    perf_sorted.to_csv(OUT_PATH, index=False)
    print(f"\nSaved full ranking to {OUT_PATH}")


if __name__ == "__main__":
    main()

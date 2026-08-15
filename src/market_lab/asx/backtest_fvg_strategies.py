"""
Backtest two FVG strategies on selected ASX stocks.

Strategies:
1) FVGScalpingStrategy  (1-minute data, short lookback due Yahoo limits)
2) FVGDayTradeStrategy  (5-minute data, longer lookback)

Run:
    .venv/bin/python asx/backtest_fvg_strategies.py
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

# Allow running as a script from repository root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from market_lab.strategies import (
    BacktestConfig,
    BacktestEngine,
    FVGDayTradeConfig,
    FVGDayTradeStrategy,
    FVGScalpingConfig,
    FVGScalpingStrategy,
)


ASX_SYMBOLS = [
    "BHP.AX",
    "CBA.AX",
    "CSL.AX",
    "NAB.AX",
    "WBC.AX",
]


def _print_result(label: str, result) -> None:
    print("\n" + "=" * 80)
    print(label)
    print("=" * 80)
    print(f"Trades: {result.metrics['n_trades']}")
    print(f"Total P&L: {result.metrics['total_pnl']:.4f}")
    print(f"Win Rate: {result.metrics['win_rate']:.1f}%")
    print(f"Profit Factor: {result.metrics['profit_factor']:.2f}")
    print(f"Max Drawdown: {result.metrics['max_drawdown']:.4f}")

    print("\nPer-symbol metrics:")
    for sym, metrics in result.symbol_metrics.items():
        print(
            f"  {sym}: trades={metrics['n_trades']}, "
            f"pnl={metrics['total_pnl']:.4f}, win_rate={metrics['win_rate']:.1f}%"
        )


def main() -> None:
    out_dir = Path("asx/outputs")
    out_dir.mkdir(parents=True, exist_ok=True)

    today = date.today()

    # 1m data is limited by Yahoo; keep window short.
    scalp_start = today - timedelta(days=7)
    scalp_end = today
    scalp_engine = BacktestEngine(
        BacktestConfig(
            symbols=ASX_SYMBOLS,
            start_date=scalp_start.isoformat(),
            end_date=scalp_end.isoformat(),
            interval="1m",
        )
    )
    scalp_strategy = FVGScalpingStrategy(
        FVGScalpingConfig(tick_size=0.01, risk_reward=3.0)
    )
    scalp_result = scalp_engine.run(scalp_strategy)
    _print_result(
        f"FVG Scalping Strategy (1m) | {scalp_start.isoformat()} to {scalp_end.isoformat()}",
        scalp_result,
    )

    # 5m data supports longer recent history.
    day_start = today - timedelta(days=45)
    day_end = today
    day_engine = BacktestEngine(
        BacktestConfig(
            symbols=ASX_SYMBOLS,
            start_date=day_start.isoformat(),
            end_date=day_end.isoformat(),
            interval="5m",
        )
    )
    day_strategy = FVGDayTradeStrategy(
        FVGDayTradeConfig(tick_size=0.01, risk_reward=2.0)
    )
    day_result = day_engine.run(day_strategy)
    _print_result(
        f"FVG Day Strategy (5m) | {day_start.isoformat()} to {day_end.isoformat()}",
        day_result,
    )

    # Persist outputs for review.
    scalp_trades_file = out_dir / "fvg_scalping_asx_trades.csv"
    scalp_metrics_file = out_dir / "fvg_scalping_asx_metrics.csv"
    day_trades_file = out_dir / "fvg_day_trade_asx_trades.csv"
    day_metrics_file = out_dir / "fvg_day_trade_asx_metrics.csv"

    scalp_result.trades.to_csv(scalp_trades_file, index=False)
    pd.DataFrame.from_dict(scalp_result.symbol_metrics, orient="index").reset_index().rename(
        columns={"index": "symbol"}
    ).to_csv(scalp_metrics_file, index=False)

    day_result.trades.to_csv(day_trades_file, index=False)
    pd.DataFrame.from_dict(day_result.symbol_metrics, orient="index").reset_index().rename(
        columns={"index": "symbol"}
    ).to_csv(day_metrics_file, index=False)

    print("\nSaved outputs:")
    print(f"  {scalp_trades_file}")
    print(f"  {scalp_metrics_file}")
    print(f"  {day_trades_file}")
    print(f"  {day_metrics_file}")


if __name__ == "__main__":
    main()

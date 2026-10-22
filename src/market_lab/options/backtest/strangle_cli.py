"""CSV entry point and deliberately synthetic fixtures for strangle replay."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
from io import BytesIO
from pathlib import Path

import pandas as pd

from market_lab.forecasting.distribution.config import symbol
from market_lab.forecasting.distribution.data.storage import save_csv, save_json
from .strangle import StrangleRules, StrangleTrade, compare_targets


def add_parser(subparsers):
    parser = subparsers.add_parser("strangle", help="Replay independent call/put exits from intraday quotes")
    parser.add_argument("--quotes", type=Path, help="Contract bid/ask quote CSV")
    parser.add_argument("--trades", type=Path, help="Point-in-time entry instructions CSV")
    parser.add_argument("--sessions", type=Path, help="Exchange open/close calendar CSV")
    parser.add_argument("--symbols", nargs="+", help="Optional US ticker filter; defaults to all input trades")
    parser.add_argument("--take-profits", type=float, nargs="+", default=[.10, .15], help="Fractions, e.g. 0.10 0.15")
    parser.add_argument("--stop-loss", type=float, help="Optional per-leg loss fraction, e.g. 0.50")
    parser.add_argument("--remaining-leg", choices=["hold", "close", "breakeven"], default="hold")
    parser.add_argument("--remaining-max-minutes", type=float, help="Elapsed minutes after the first leg exits")
    parser.add_argument("--fee-per-contract", type=float, default=.65, help="Dollars per contract per side")
    parser.add_argument("--slippage-per-share", type=float, default=0.)
    parser.add_argument("--max-quote-age-seconds", type=float, default=60.)
    parser.add_argument("--entry-window-seconds", type=float, default=60.)
    parser.add_argument("--exit-window-seconds", type=float, default=60.)
    parser.add_argument("--validation-start", help="Timezone-aware cutoff, e.g. 2026-01-01T00:00:00Z")
    parser.add_argument("--seed", type=int, default=42, help="Reproducible block-bootstrap seed")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/strangle"))
    parser.add_argument("--demo", action="store_true", help="Run synthetic mechanics examples, not market data")


def synthetic_strangles():
    """Small deterministic quote paths with wins, losses and different exit order."""
    trades, quotes, sessions = [], [], []
    paths = [
        [(1.90, 1.90), (2.25, 1.50), (1.50, 2.35), (1.30, 1.60)],
        [(1.90, 1.90), (1.50, 2.35), (2.40, 1.60), (1.70, 1.60)],
        [(1.90, 1.90), (2.25, 1.50), (2.30, .90), (2.50, .30)],
        [(1.90, 1.90), (1.70, 1.80), (1.60, 1.50), (.80, .70)],
    ]
    for i, day in enumerate(pd.date_range("2026-01-05", periods=4, freq="D", tz="UTC")):
        entry = day + pd.Timedelta(hours=15)
        trade = StrangleTrade(f"synthetic-{i + 1}", "DEMO", entry, entry + pd.Timedelta(minutes=3),
                              pd.Timestamp("2026-01-23T21:00:00Z"), 70., "DEMO-C72", "DEMO-P68", 72., 68.)
        trades.append(asdict(trade))
        sessions.append({"open_at": day + pd.Timedelta(hours=14, minutes=30), "close_at": day + pd.Timedelta(hours=21)})
        for minute, prices in enumerate(paths[i]):
            for contract, bid in zip((trade.call_contract, trade.put_contract), prices):
                quotes.append({"timestamp": entry + pd.Timedelta(minutes=minute), "contract": contract,
                               "bid": bid, "ask": bid + .10, "bid_size": 10, "ask_size": 10})
    return pd.DataFrame(quotes), pd.DataFrame(trades), pd.DataFrame(sessions)


def run(args):
    if args.demo:
        if any(p is not None for p in (args.quotes, args.trades, args.sessions)):
            raise ValueError("Use either --demo or the three input CSVs.")
        quotes, trades, sessions = synthetic_strangles()
        out = args.output_dir / "demo"
        source = "synthetic_mechanics_only"
        input_files = None
    else:
        if any(p is None for p in (args.quotes, args.trades, args.sessions)):
            raise ValueError("Supply --quotes, --trades and --sessions, or use --demo.")
        payloads = {name: getattr(args, name).read_bytes() for name in ("quotes", "trades", "sessions")}
        quotes, trades, sessions = (pd.read_csv(BytesIO(payloads[name])) for name in ("quotes", "trades", "sessions"))
        input_files = {name: {"path": str(getattr(args, name).resolve()), "sha256": hashlib.sha256(payload).hexdigest()}
                       for name, payload in payloads.items()}
        out = args.output_dir
        source = "user_supplied_contract_quotes"
    if args.symbols:
        codes = {symbol(s) for s in args.symbols}
        trades = trades[trades.symbol.map(symbol).isin(codes)]
    rules = StrangleRules(**{name: getattr(args, name) for name in StrangleRules.__dataclass_fields__ if name != "take_profit"})
    summary, ledger = compare_targets(quotes, trades, sessions, targets=args.take_profits, rules=rules,
                                      validation_start=args.validation_start, seed=args.seed)
    summary["source"] = source
    summary["input_files"] = input_files
    summary["implementation_sha256"] = hashlib.sha256(Path(__file__).with_name("strangle.py").read_bytes()).hexdigest()
    save_csv(out / "trades.csv", ledger)
    save_json(out / "summary.json", summary)
    if args.demo:
        for name, frame in (("quotes", quotes), ("entries", trades), ("sessions", sessions)):
            save_csv(out / f"example_{name}.csv", frame)
    print(f"Strangle results ({source}): {out.resolve()}")
    for score in summary["scores"]:
        metrics = score["paired_metrics"]
        result = (f"mean net return {metrics['mean_net_return']:.2%}; position wins {metrics['position_win_rate']:.1%}; "
                  f"both targets {metrics['both_targets_hit_rate']:.1%}") if metrics["trades"] else "no fully paired completed trades"
        print(f"  {score['split']} | TP {score['take_profit']:.0%} | {metrics['trades']} paired trades | {result}")
    if summary["excluded_from_paired_comparison"]:
        print(f"  Excluded {len(summary['excluded_from_paired_comparison'])} trades from paired comparison; inspect status and issue in trades.csv.")
    if summary["selected_target_from_training"] is not None:
        print(f"  Target selected using training data only: {summary['selected_target_from_training']:.0%}")
    return 0

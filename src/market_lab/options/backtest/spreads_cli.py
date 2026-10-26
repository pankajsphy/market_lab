"""CSV interface for package strategies, and deliberately synthetic ratio/backspread examples."""
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
import hashlib

import pandas as pd

from market_lab.forecasting.distribution.config import symbol
from market_lab.forecasting.distribution.data.storage import save_csv, save_json
from . import catalog
from .packages import PackageStructure
from .spreads import SpreadStructure, SpreadRules, SpreadTrade


def add_parser(subparsers):
    parser = subparsers.add_parser("spread", help="Replay multi-leg option strategies as packages")
    parser.add_argument("--strategy", choices=list(catalog.STRATEGIES), default="ratio_spread")
    parser.add_argument("--option-type", choices=["call", "put"],
                        help="Ratio spreads and backspreads only; default call")
    parser.add_argument("--long-count", type=int, help="Long contracts per unit; default 1 for ratio, 2 for backspread")
    parser.add_argument("--short-count", type=int, help="Short contracts per unit; default 2 for ratio, 1 for backspread")
    parser.add_argument("--capital-basis", type=float, default=1000.,
                        help="Reference dollars per unit, for strategies whose return basis is capital; not margin or maximum loss")
    for name in ("quotes", "trades", "sessions"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--symbols", nargs="+")
    parser.add_argument("--take-profits", type=float, nargs="+", default=[.10, .15], help="Fractions of the return basis")
    parser.add_argument("--stop-loss", type=float, help="Optional net package loss / the return basis")
    for name in ("fee_per_contract", "slippage_per_share", "max_quote_age_seconds", "entry_window_seconds", "exit_window_seconds"):
        parser.add_argument("--" + name.replace("_", "-"), type=float, default=getattr(SpreadRules(), name))
    parser.add_argument("--validation-start", help="Timezone-aware training/validation cutoff")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/spreads"))
    parser.add_argument("--demo", action="store_true")


def synthetic_spreads(structure=None):
    """Four invented paths; never used as evidence of a stock's profitability."""
    structure = structure or SpreadStructure()
    trades, quotes, sessions = [], [], []
    near_strike, far_strike = 70., 75. if structure.option_type == "call" else 65.
    near, far = f"DEMO-{structure.option_type}-70", f"DEMO-{structure.option_type}-{far_strike:g}"
    if structure.strategy == "ratio_spread":
        long, short, long_k, short_k = near, far, near_strike, far_strike
    else:
        long, short, long_k, short_k = far, near, far_strike, near_strike
    paths = [
        [(3.9, 1.9), (5.1, 1.5), (5.2, 1.4), (5., 1.5)],
        [(3.9, 1.9), (7., 4.), (9., 6.), (9., 6.)],
        [(3.9, 1.9), (3., 1.3), (2.4, .8), (2.4, .8)],
        [(3.9, 1.9), (6., 4.), (10., 9.), (10., 9.)],
    ]
    for i, day in enumerate(pd.date_range("2026-01-05", periods=4, tz="UTC")):
        entry = day + pd.Timedelta(hours=15)
        trade = SpreadTrade(f"synthetic-{i+1}", "DEMO", entry, entry + pd.Timedelta(minutes=3),
                            pd.Timestamp("2026-01-23T21:00:00Z"), 70., long, short, long_k, short_k)
        trades.append(asdict(trade))
        sessions.append({"open_at": day + pd.Timedelta(hours=14, minutes=30), "close_at": day + pd.Timedelta(hours=21)})
        for minute, bids in enumerate(paths[i]):
            for contract, bid in zip((near, far), bids):
                quotes.append({"timestamp": entry + pd.Timedelta(minutes=minute), "contract": contract,
                               "bid": bid, "ask": bid + .1, "bid_size": 10000, "ask_size": 10000})
    return pd.DataFrame(quotes), pd.DataFrame(trades), pd.DataFrame(sessions)


def run(args):
    from .service import _engine, demo_frames

    settings = {k: getattr(args, k) for k in ("strategy", "long_count", "short_count", "capital_basis")}
    if catalog.get(args.strategy).typed:
        structure = SpreadStructure(option_type=args.option_type or "call", **settings)
    else:
        structure = PackageStructure(option_type=args.option_type, **settings)
    compare, files = _engine(structure)
    if args.demo:
        if any(getattr(args, k) is not None for k in ("quotes", "trades", "sessions")):
            raise ValueError("Use either --demo or the three input CSVs.")
        if args.symbols:
            raise ValueError("The demo uses DEMO; supply historical files to test real stocks.")
        quotes, trades, sessions = demo_frames(structure)
        source, inputs, out = "synthetic_mechanics_only", None, args.output_dir / "demo"
    else:
        if any(getattr(args, k) is None for k in ("quotes", "trades", "sessions")):
            raise ValueError("Supply --quotes, --trades and --sessions, or use --demo.")
        data = {k: getattr(args, k).read_bytes() for k in ("quotes", "trades", "sessions")}
        quotes, trades, sessions = (pd.read_csv(BytesIO(data[k])) for k in ("quotes", "trades", "sessions"))
        inputs = {k: {"path": str(getattr(args, k).resolve()), "sha256": hashlib.sha256(v).hexdigest()} for k, v in data.items()}
        source, out = "user_supplied_contract_quotes", args.output_dir
        if args.symbols:
            trades = trades[trades.symbol.map(symbol).isin({symbol(s) for s in args.symbols})]
    rules = SpreadRules(**{k: getattr(args, k) for k in SpreadRules.__dataclass_fields__ if k != "take_profit"})
    summary, ledger = compare(quotes, trades, sessions, structure=structure, rules=rules,
                                      targets=args.take_profits, validation_start=args.validation_start, seed=args.seed)
    summary.update(source=source, input_files=inputs, input_symbols=sorted(ledger.symbol.unique()),
                   implementation_sha256=hashlib.sha256(b"".join(Path(__file__).with_name(f).read_bytes()
                                                                 for f in files)).hexdigest())
    save_csv(out / "trades.csv", ledger)
    save_json(out / "summary.json", summary)
    if args.demo:
        for name, frame in (("quotes", quotes), ("entries", trades), ("sessions", sessions)):
            save_csv(out / f"example_{name}.csv", frame)
    print(f"{catalog.get(structure.strategy).label} ({structure.option_type or 'fixed types'}) results ({source}): {out.resolve()}")
    for score in summary["scores"]:
        m = score["paired_metrics"]
        value = f"mean net return {m['mean_net_return']:.2%}" if m["trades"] else "no fully paired completed trades"
        print(f"  {score['split']} | TP {score['take_profit']:.0%} | {m['trades']} paired trades | {value}")
    return 0

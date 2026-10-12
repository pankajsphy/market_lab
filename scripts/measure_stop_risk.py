"""Walk-forward validation of every stop-risk method across the squeeze universe.

Thin CLI over `probabilities.stop_risk.run_calibration` (the weekly task runs
the same function). Needs the cached short interest from
`scripts/measure_squeeze.py` for the squeeze-score bands the pooled prior is
conditioned on; names without it pool under "unknown".

Usage: uv run python scripts/measure_stop_risk.py [--limit N] [--symbols A,B]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--symbols")
    args = parser.parse_args()

    from measure_squeeze import load_universe

    from market_lab.probabilities.stop_risk import run_calibration

    symbols = args.symbols.split(",") if args.symbols else load_universe()
    symbols = symbols[: args.limit] if args.limit else symbols
    out = run_calibration(symbols, progress=lambda m: print(m, flush=True))
    if not out.get("predictions"):
        print("no predictions", out.get("failures"), file=sys.stderr)
        return 1
    OUT = ROOT / "scripts" / "outputs" / "squeeze"
    OUT.mkdir(parents=True, exist_ok=True)
    out["frame"].to_csv(OUT / "stop_risk_predictions.csv", index=False)
    sc = out["scores"]
    print(f"\n{out['predictions']} predictions over {out['names']} names; base rate {sc.attrs['base_rate']:.4f}")
    with pd.option_context("display.width", 200):
        print(sc[["method", "n", "brier", "skill", "mean_predicted", "observed"]].round(5).to_string(index=False))
    print(f"\nbest: {out['best']}; failures: {len(out['failures'])} {out['failures'][:5]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

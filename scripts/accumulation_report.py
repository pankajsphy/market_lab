"""Print the accumulation report for one or more tickers.

The same report the Research page's Accumulation panel shows and the Claude
brief quotes (`dashboard_api.accumulation_routes.build`), on the command line:

    python scripts/accumulation_report.py 4DX.AX LTR.AX
    python scripts/accumulation_report.py AAPL          # US names need OpenD running

Readings use completed sessions only and rank each against the stock's own
past year. ASX short interest comes from the local ASIC cache -- run
scripts/refresh_asic_shorts.py first if it is stale.

Successor to the standalone asx_accumulation_monitor.py; see docs/accumulation.md
for what changed and why.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from market_lab.dashboard_api.accumulation_routes import brief_lines, build  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("symbols", nargs="+", help="e.g. 4DX.AX LTR.AX AAPL")
    args = parser.parse_args(argv)
    for symbol in args.symbols:
        symbol = symbol.strip().upper()
        print(f"--- {symbol} ---")
        try:
            report = build(symbol)
        except Exception as exc:
            print(f"  no report: {exc}\n")
            continue
        for line in brief_lines(symbol, report):
            print(" ", line)
        shorts = report["shorts"]
        if shorts["available"]:
            last = shorts["points"][-1]
            first = shorts["points"][max(0, len(shorts["points"]) - 21)]
            print(f"  - short interest ({shorts['source']}): {last['percent']:.2f}% at {last['date']}, "
                  f"{last['percent'] - first['percent']:+.2f}pp since {first['date']}")
        else:
            print(f"  - short interest: {shorts['detail']}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Print a real-time quote for one or more stock codes.

Usage:
    python quote.py US.AAPL
    python quote.py US.AAPL US.TSLA HK.00700
"""

from __future__ import annotations

import sys

from market_lab.data.moomoo_client import MoomooClient


def main(codes: list[str]) -> None:
    if not codes:
        print("Usage: python quote.py <CODE> [<CODE> ...]")
        print("Example: python quote.py US.AAPL")
        sys.exit(1)

    with MoomooClient() as client:
        quotes = client.get_stock_quote(codes)

    for q in quotes:
        change = q["last_price"] - q["prev_close_price"]
        change_pct = (change / q["prev_close_price"]) * 100 if q["prev_close_price"] else 0
        print(
            f"{q['code']:<12} {q.get('name', ''):<20} "
            f"last={q['last_price']:>10.2f}  "
            f"chg={change:+.2f} ({change_pct:+.2f}%)  "
            f"open={q['open_price']:.2f}  high={q['high_price']:.2f}  "
            f"low={q['low_price']:.2f}  vol={q['volume']:,}"
        )

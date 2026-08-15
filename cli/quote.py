#!/usr/bin/env python3
"""Print a real-time quote for one or more stock codes.

Usage:
    python quote.py US.AAPL
    python quote.py US.AAPL US.TSLA HK.00700
"""

from __future__ import annotations

import sys

from market_lab.core.cli.quote import main

if __name__ == "__main__":
    main(sys.argv[1:])

#!/usr/bin/env python3
"""ICT-style multi-timeframe top-down bias check, e.g. Daily -> H4 -> H1 -> M15.

See market_lab.core.cli.topdown for the full description and usage examples
(`python topdown.py --help`).
"""

from __future__ import annotations

from market_lab.core.cli.topdown import main

if __name__ == "__main__":
    main()

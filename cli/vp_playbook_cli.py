#!/usr/bin/env python3
"""Command-line entry points: `vp-backtest` and `vp-scan`.

See market_lab.scanning.cli for the actual implementation -- this is a thin
wrapper, matching the other scripts in this directory (the logic lives in
the installed package so `[project.scripts]` can reference it as a real
console command; this file remains for direct `python cli/vp_playbook_cli.py`
invocation too).
"""

from __future__ import annotations

import sys

from market_lab.scanning.cli import backtest_main, scan_main

if __name__ == "__main__":
    backtest_main(sys.argv[1:])

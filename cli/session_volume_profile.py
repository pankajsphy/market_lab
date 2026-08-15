#!/usr/bin/env python3
"""Per-session Auto-Anchored Volume Profile: every trading session gets its
own Value Area box, Point of Control line, and session-reset VWAP.

See market_lab.core.cli.session_volume_profile for the full description and
usage examples (`python session_volume_profile.py --help`).
"""

from __future__ import annotations

from market_lab.core.cli.session_volume_profile import main

if __name__ == "__main__":
    main()

"""Per-session Auto-Anchored Volume Profile CLI: every trading session (one
calendar day of intraday bars) in the window gets its own Value Area box,
Point of Control line, and session-reset VWAP, plus the previous session's
High/Close/Low/VWAP projected forward as reference lines, and a stats panel
for the current session.

See market_lab.core.session_volume_profile for the core logic, and
market_lab.core.volume_profile for the single-anchor version this builds on
(same POC/Value-Area math, applied once per session here instead of once for
a whole user-chosen window).

Optionally overlays a *separate*, continuous whole-chart indicator: VWAP
with +/-1 and +/-2 standard-deviation bands (--vwap-bands), anchored at the
start of the rendered window by default.

Usage:
    python session_volume_profile.py US.AAPL
    python session_volume_profile.py US.AAPL --ktype 15min --sessions 8
    python session_volume_profile.py US.AAPL --sessions 5 --vwap-bands
    python session_volume_profile.py US.AAPL -o outputs/aapl_sessions.png
"""

from __future__ import annotations

import argparse
import datetime as dt

import pandas as pd

from market_lab.core.cli.base import BaseCommand, KtypeArgMixin
from market_lab.data.moomoo_client import MoomooClient
from market_lab.core.indicators import anchored_vwap_bands
from market_lab.core.ktypes import MINUTES_PER_BAR
from market_lab.core.session_volume_profile import (
    assign_positions,
    build_sessions,
    build_text_report,
    estimate_max_count,
    estimate_start_date,
    plot_session_volume_profile_chart,
)


class SessionVolumeProfileCommand(BaseCommand, KtypeArgMixin):
    __doc__ = __doc__
    default_output_filename = "session_volume_profile.png"
    default_ktype = "5min"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        self.add_ktype_argument(
            parser,
            help="Intraday candle interval: friendly (5min, 15min, 1h, ...) or native Moomoo names. "
            "Default 5min. A daily-or-coarser interval degenerates each session to ~1 bar.",
        )
        parser.add_argument(
            "--sessions", type=int, default=10,
            help="Number of most-recent trading sessions to show (default 10).",
        )
        parser.add_argument("--bins", type=int, default=24, help="Price bins per session's profile (default 24).")
        parser.add_argument(
            "--value-area-pct", type=float, default=0.70,
            help="Value Area volume fraction per session (default 0.70).",
        )
        parser.add_argument(
            "--vwap-bands", action="store_true",
            help="Overlay a continuous whole-chart VWAP +/-1/+/-2 std-dev band (off by default).",
        )
        parser.add_argument(
            "--vwap-bands-anchor", default=None,
            help="Anchor date 'YYYY-MM-DD' for --vwap-bands (default: start of the rendered window).",
        )
        parser.add_argument("--vwap-band-k1", type=float, default=1.0, help="Inner band std-dev multiple (default 1.0).")
        parser.add_argument("--vwap-band-k2", type=float, default=2.0, help="Outer band std-dev multiple (default 2.0).")
        parser.add_argument(
            "--profile-width-frac", type=float, default=0.5,
            help="Width of each session's histogram relative to that session's own bar span (default 0.5).",
        )

    def execute(self, args: argparse.Namespace, output_path: str) -> bool:
        if MINUTES_PER_BAR.get(args.ktype, 1440) >= 1440:
            print(f"Note: --ktype {args.ktype} is daily-or-coarser -- each session will only have ~1 bar.\n")

        start = estimate_start_date(args.sessions, dt.date.today())
        max_count = estimate_max_count(args.sessions, args.ktype)

        with MoomooClient() as client:
            df = client.get_historical_klines(args.code, ktype=args.ktype, start=start, max_count=max_count)

        if df.empty:
            print(f"No data returned for {args.code} ({args.ktype}). Check the code and market coverage.")
            return False

        all_sessions = build_sessions(df, args.bins, args.value_area_pct)
        if not all_sessions:
            print("No sessions could be split from the fetched data.")
            return False

        sessions = all_sessions[-args.sessions:]
        if len(all_sessions) < args.sessions:
            print(f"Note: only {len(all_sessions)} session(s) available (requested {args.sessions}).")

        chart_df = pd.concat([s.df for s in sessions])
        assign_positions(sessions)

        current_price = float(chart_df["close"].iloc[-1])
        prev_session = sessions[-2] if len(sessions) >= 2 else None

        bands = None
        if args.vwap_bands:
            anchor = args.vwap_bands_anchor or chart_df.index[0]
            bands = anchored_vwap_bands(chart_df, anchor=anchor, k1=args.vwap_band_k1, k2=args.vwap_band_k2)

        print(build_text_report(args.code, args.ktype, sessions, current_price, args.value_area_pct))

        plot_session_volume_profile_chart(
            args.code, chart_df, sessions, prev_session, bands,
            args.value_area_pct, args.profile_width_frac, output_path,
        )
        return True


def main() -> None:
    SessionVolumeProfileCommand().main()


if __name__ == "__main__":
    main()

"""Anchored Volume Profile CLI: how traded volume is distributed across price
levels from a chosen anchor date through the most recent bar.

See market_lab.core.volume_profile for the POC/Value-Area math.

Usage:
    python volume_profile.py US.AAPL --anchor 2026-06-01
    python volume_profile.py US.AAPL --anchor 2026-01-01 --bins 40 --ktype 1h
    python volume_profile.py US.AAPL --anchor 2026-06-01 --chart-type candle
    python volume_profile.py US.AAPL --anchor 2026-06-01 -o outputs/aapl_vp.png
"""

from __future__ import annotations

import argparse

from market_lab.core.cli.base import BaseCommand, ChartTypeArgMixin, KtypeArgMixin
from market_lab.data.moomoo_client import MoomooClient
from market_lab.core.volume_profile import (
    classify_relative_to_profile,
    compute_volume_profile,
    plot_anchored_profile_candle_chart,
    plot_anchored_profile_line_chart,
)


class VolumeProfileCommand(BaseCommand, KtypeArgMixin, ChartTypeArgMixin):
    __doc__ = __doc__
    default_output_filename = "volume_profile.png"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--anchor", required=True,
            help="Anchor date 'YYYY-MM-DD' -- the profile covers this date through the most recent bar.",
        )
        self.add_ktype_argument(
            parser,
            help="Candle interval: friendly (5min, 15min, 1h, 4h, day, week, month, ...) "
            "or native Moomoo names (K_5M, K_240M, ...). Default K_DAY (daily).",
        )
        parser.add_argument(
            "--bins", type=int, default=24,
            help="Number of price bins spanning the anchored window's [low, high] (default 24).",
        )
        parser.add_argument(
            "--value-area-pct", type=float, default=0.70,
            help="Fraction of volume the Value Area should capture, centered on the POC (default 0.70).",
        )
        self.add_chart_type_argument(
            parser,
            help="Chart style: 'line' (close price) or 'candle' (OHLC candlesticks via mplfinance). Default line.",
        )

    def execute(self, args: argparse.Namespace, output_path: str) -> bool:
        with MoomooClient() as client:
            df = client.get_historical_klines(args.code, ktype=args.ktype, start=args.anchor, max_count=5000)

        if df.empty:
            print(f"No data returned for {args.code} from anchor {args.anchor}. Check the code, date, and market coverage.")
            return False

        profile = compute_volume_profile(df, num_bins=args.bins, value_area_pct=args.value_area_pct)
        if profile is None:
            print("Not enough price range in the anchored window to build a profile.")
            return False

        anchor_date = df.index[0]
        current_price = float(df["close"].iloc[-1])
        zone = classify_relative_to_profile(current_price, profile)

        print(f"\n=== {args.code} Anchored Volume Profile ({args.ktype}) ===")
        print(f"Anchor -> latest:   {anchor_date.date()} -> {df.index[-1].date()}  ({len(df)} bars)")
        print(f"Point of Control:   {profile.poc_price:.2f}  ({profile.poc_volume:,.0f} volume in that bin)")
        print(f"Value Area:         {profile.val:.2f} - {profile.vah:.2f}  ({profile.va_volume_pct:.1f}% of volume)")
        print(f"Total volume:       {profile.total_volume:,.0f}")
        print(f"Current price:      {current_price:.2f}  ({zone})")

        if args.chart_type == "candle":
            plot_anchored_profile_candle_chart(args.code, df, profile, anchor_date, output_path)
        else:
            plot_anchored_profile_line_chart(args.code, df, profile, anchor_date, output_path)

        return True


def main() -> None:
    VolumeProfileCommand().main()


if __name__ == "__main__":
    main()

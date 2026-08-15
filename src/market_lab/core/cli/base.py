"""Shared CLI scaffolding: the `code` positional, `-o/--output` flag +
output-path resolution, and the final "Chart saved to" print, common to
every chart-producing command. `KtypeArgMixin`/`ChartTypeArgMixin` bundle
the `--ktype`/`--chart-type` flag + resolution idiom shared by *some* (not
all) commands -- each concrete command calls a mixin's `add_*_argument`
explicitly, at whatever position its own `--help` output already has it, so
no fixed base-class ordering or `super()` chaining is involved.
"""

from __future__ import annotations

import argparse
import os
from abc import ABC, abstractmethod

from market_lab.core.chart_paths import ticker_output_path
from market_lab.core.ktypes import resolve_ktype


class BaseCommand(ABC):
    default_output_filename: str

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            description=self.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
        )
        parser.add_argument("code", help="Stock code, e.g. US.AAPL, HK.00700")
        self.add_arguments(parser)  # subclass controls flag order here
        parser.add_argument(
            "-o", "--output", default=None,
            help=f"Output PNG path (default outputs/<TICKER>/{self.default_output_filename})",
        )
        return parser

    @abstractmethod
    def add_arguments(self, parser: argparse.ArgumentParser) -> None: ...

    @abstractmethod
    def execute(self, args: argparse.Namespace, output_path: str) -> bool:
        """Return True if a chart was saved (prints 'Chart saved to');
        False to bail out silently (e.g. empty data)."""

    def resolve_output_path(self, args: argparse.Namespace) -> str:
        return args.output or str(ticker_output_path(args.code, self.default_output_filename))

    def main(self) -> None:
        args = self.build_parser().parse_args()
        if isinstance(self, KtypeArgMixin) and not self.resolve_ktype_arg(args):
            return
        output_path = self.resolve_output_path(args)
        if self.execute(args, output_path):
            print(f"\nChart saved to: {os.path.abspath(output_path)}")


class KtypeArgMixin:
    """--ktype flag + resolve-or-print-and-bail idiom, shared by commands
    with a single candle interval (analyze, volume_profile, session_volume_profile).

    Each command passes its own exact --help text to add_ktype_argument
    (wording differs per command today), rather than the mixin imposing one.
    """

    default_ktype = "K_DAY"

    def add_ktype_argument(self, parser: argparse.ArgumentParser, help: str) -> None:
        parser.add_argument("--ktype", default=self.default_ktype, help=help)

    def resolve_ktype_arg(self, args: argparse.Namespace) -> bool:
        try:
            args.ktype = resolve_ktype(args.ktype)
            return True
        except ValueError as e:
            print(e)
            return False


class ChartTypeArgMixin:
    """--chart-type line|candle flag, shared by commands that support both
    (analyze, topdown, volume_profile). Each command passes its own exact
    --help text (wording differs per command today)."""

    def add_chart_type_argument(self, parser: argparse.ArgumentParser, help: str) -> None:
        parser.add_argument("--chart-type", choices=["line", "candle"], default="line", help=help)

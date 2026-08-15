"""Shared helper so every CLI script saves charts under a consistent
outputs/<TICKER>/ layout by default, e.g. outputs/US_AAPL/analysis.png.
"""

from __future__ import annotations

from pathlib import Path

OUTPUT_DIR = Path("outputs")


def ticker_output_path(code: str, filename: str) -> Path:
    """Default chart path for `code`, nested under outputs/<TICKER>/.

    Creates the per-ticker folder if it doesn't exist yet. Callers should
    only use this for the *default* path -- an explicit `-o`/`--output`
    from the user should still be honored as-is.
    """
    ticker_dir = OUTPUT_DIR / code.replace(".", "_")
    ticker_dir.mkdir(parents=True, exist_ok=True)
    return ticker_dir / filename

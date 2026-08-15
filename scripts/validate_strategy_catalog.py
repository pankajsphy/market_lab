#!/usr/bin/env python3
"""Validate that STRATEGIES.md registry keys match STRATEGY_REGISTRY keys."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from market_lab.strategies.registry import STRATEGY_REGISTRY


def _catalog_keys(catalog_path: Path, *, stop_before: str | None = None) -> set[str]:
    """Registry-key cells from the first markdown table in the file, i.e.
    the Generic Strategies table -- stop at `stop_before` (a line prefix)
    so the second table (vp_playbook SETUP_REGISTRY, not yet covered by
    this checker) doesn't get folded into the same key set.
    """
    keys: set[str] = set()
    key_pattern = re.compile(r"^\|\s*`([^`]+)`\s*\|")

    for line in catalog_path.read_text(encoding="utf-8").splitlines():
        if stop_before and line.startswith(stop_before):
            break
        match = key_pattern.match(line)
        if match:
            keys.add(match.group(1).strip())

    return keys


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    catalog_path = repo_root / "docs" / "STRATEGIES.md"

    if not catalog_path.exists():
        print(f"ERROR: Missing catalog file: {catalog_path}")
        return 1

    registry_keys = set(STRATEGY_REGISTRY.keys())
    catalog_keys = _catalog_keys(catalog_path, stop_before="## `vp_playbook`")

    missing_in_catalog = sorted(registry_keys - catalog_keys)
    missing_in_registry = sorted(catalog_keys - registry_keys)

    if not missing_in_catalog and not missing_in_registry:
        print("OK: STRATEGIES.md and STRATEGY_REGISTRY are in sync.")
        print(f"Keys validated: {len(registry_keys)}")
        return 0

    print("ERROR: Strategy catalog mismatch detected.")
    if missing_in_catalog:
        print("- Missing in STRATEGIES.md:")
        for key in missing_in_catalog:
            print(f"  - {key}")
    if missing_in_registry:
        print("- Missing in STRATEGY_REGISTRY:")
        for key in missing_in_registry:
            print(f"  - {key}")

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

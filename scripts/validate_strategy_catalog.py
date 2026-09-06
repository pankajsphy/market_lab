#!/usr/bin/env python3
"""Validate that docs/STRATEGIES.md and the registries agree.

Covers both registries. `STRATEGY_REGISTRY` keys must appear in the generic
strategies table, and `SETUP_REGISTRY` keys anywhere in the setup sections
after it -- closing the gap STRATEGIES.md itself used to flag ("It does not
yet check SETUP_REGISTRY against the second table").

Setups are also checked for declaring horizons that actually exist, since a
typo there silently removes a setup from every sweep rather than failing.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from market_lab.horizons import HORIZONS
from market_lab.strategies.registry import SETUP_REGISTRY, STRATEGY_REGISTRY

_KEY_CELL = re.compile(r"^\|\s*`([^`]+)`\s*\|")
_SETUPS_HEADING = "## Setups"
# The filters table also has backticked first cells, but filters are not
# registry entries -- stop before it rather than reporting each as a missing setup.
_FILTERS_HEADING = "### Context filters"


def _keys_between(lines: list[str], *, start_after: str | None, stop_before: str | None) -> set[str]:
    """Registry-key cells from the markdown tables in one section."""
    keys: set[str] = set()
    started = start_after is None

    for line in lines:
        if not started:
            started = line.startswith(start_after)
            continue
        if stop_before and line.startswith(stop_before):
            break
        match = _KEY_CELL.match(line)
        if match:
            keys.add(match.group(1).strip())

    return keys


def _report(label: str, registry_keys: set[str], catalog_keys: set[str]) -> bool:
    missing_in_catalog = sorted(registry_keys - catalog_keys)
    missing_in_registry = sorted(catalog_keys - registry_keys)

    if not missing_in_catalog and not missing_in_registry:
        print(f"OK: {label} in sync ({len(registry_keys)} keys).")
        return True

    print(f"ERROR: {label} mismatch.")
    for key in missing_in_catalog:
        print(f"  - missing in STRATEGIES.md: {key}")
    for key in missing_in_registry:
        print(f"  - missing in the registry:  {key}")
    return False


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    catalog_path = repo_root / "docs" / "STRATEGIES.md"

    if not catalog_path.exists():
        print(f"ERROR: Missing catalog file: {catalog_path}")
        return 1

    lines = catalog_path.read_text(encoding="utf-8").splitlines()

    ok = _report(
        "STRATEGY_REGISTRY",
        set(STRATEGY_REGISTRY),
        _keys_between(lines, start_after=None, stop_before=_SETUPS_HEADING),
    )
    ok &= _report(
        "SETUP_REGISTRY",
        set(SETUP_REGISTRY),
        _keys_between(lines, start_after=_SETUPS_HEADING, stop_before=_FILTERS_HEADING),
    )

    for key, definition in SETUP_REGISTRY.items():
        unknown = set(definition.horizons) - set(HORIZONS)
        if unknown:
            print(f"ERROR: setup '{key}' declares unknown horizons: {sorted(unknown)}")
            ok = False
        elif not definition.horizons:
            print(f"ERROR: setup '{key}' declares no horizons, so no sweep will ever measure it")
            ok = False

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

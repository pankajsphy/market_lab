"""Contract tests for the two S/R-map setups (BigBeluga lesson 14).

The registry smoke test already covers "empty frame returns []" for every
setup; these cover the contract that actually bites -- that a level is dated
at the bar the reaction became knowable, never at the swing that formed the
zone, and that nothing is dated off the frame's index.
"""

from __future__ import annotations

import pandas as pd
import pytest

from market_lab.core.indicators import atr as compute_atr
from market_lab.strategies.setups.swing import sr_map_flip_retest, sr_map_reaction
from tests.synth import make_bars

ALL_DETECTORS = (sr_map_reaction, sr_map_flip_retest)


def _zigzag(points: list[float], bars_per_leg: int = 4) -> list[tuple]:
    rows: list[tuple] = []
    for start, end in zip(points, points[1:]):
        for i in range(bars_per_leg):
            a = start + (end - start) * i / bars_per_leg
            b = start + (end - start) * (i + 1) / bars_per_leg
            rows.append((a, max(a, b) + 0.3, min(a, b) - 0.3, b, 1000.0))
    return rows


@pytest.fixture
def swinging() -> pd.DataFrame:
    # Repeatedly revisits 100 and 110, so zones qualify on touch count.
    return make_bars(_zigzag([100, 110, 100, 110, 100, 110, 100, 110, 102]))


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_an_empty_frame(module):
    empty = pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    assert module.detect(empty, pd.Series(dtype=float)) == []


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_returns_nothing_on_a_flat_frame(module):
    df = make_bars([(100.0, 100.2, 99.8, 100.0)] * 60)
    assert module.detect(df, compute_atr(df, window=5)) == []


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_levels_are_chronological_and_dated_inside_the_frame(module, swinging):
    atr = compute_atr(swinging, window=5)
    levels = module.detect(swinging, atr)
    stamps = [lv.timestamp for lv in levels]
    assert stamps == sorted(stamps)
    for lv in levels:
        assert lv.timestamp in swinging.index, "a level dated off-index breaks default_stop_fn"
        assert lv.direction in {"long", "short"}


@pytest.mark.parametrize("module", ALL_DETECTORS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_setup_kind_matches_the_registry_key(module, swinging):
    from market_lab.strategies.registry import SETUP_REGISTRY

    levels = module.detect(swinging, compute_atr(swinging, window=5))
    for lv in levels:
        assert lv.setup_kind in SETUP_REGISTRY, "pending_levels labels live levels off setup_kind"


def test_a_reaction_is_dated_after_the_zone_that_produced_it(swinging):
    levels = sr_map_reaction.detect(swinging, compute_atr(swinging, window=5))
    for lv in levels:
        assert lv.window_start <= lv.timestamp, (
            "the level is knowable at the reaction bar, never at the swing that formed the zone"
        )


def test_a_reaction_needs_prior_tests(swinging):
    """The gate is the lesson's own: a single touch is a coincidence."""
    atr = compute_atr(swinging, window=5)
    lenient = sr_map_reaction.detect(swinging, atr, min_prior_tests=1)
    strict = sr_map_reaction.detect(swinging, atr, min_prior_tests=6)
    assert len(strict) <= len(lenient)

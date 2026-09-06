"""Measuring how each setup has actually behaved, per ticker and per horizon.

The one rule this package exists to enforce: a number here is a measurement of
what a setup did on one symbol over one window under one set of exit rules --
not a probability, not a forecast, and not comparable across horizons. Every
row carries its sample size, its horizon and the exit rules it was measured
under so that stays checkable rather than remembered.
"""

from __future__ import annotations

from market_lab.probabilities.measure import (
    EXIT_RULES,
    MIN_MEANINGFUL_SAMPLE,
    LiveLevel,
    SetupMeasurement,
    measure_setup,
    pending_levels,
    wilson_lower_bound,
)

__all__ = [
    "EXIT_RULES",
    "MIN_MEANINGFUL_SAMPLE",
    "LiveLevel",
    "SetupMeasurement",
    "measure_setup",
    "pending_levels",
    "wilson_lower_bound",
]

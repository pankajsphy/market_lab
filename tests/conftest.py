"""Shared test guards.

One rule, enforced for the whole suite: **no test opens a real connection to
the OpenD gateway.**

Every moomoo module is written to take an injected context or to be
monkeypatched at its own seam, and the existing tests do that faithfully
(`test_moomoo_routes` patches `_trade`, `test_moomoo_extras` patches
`OpenQuoteContext`). The risk is a *new* module that forgets. Without this
guard the symptom is a 15-second hang per test against a gateway that is not
running -- or worse, a suite that passes on the one machine where OpenD
happens to be up and fails everywhere else.

Patching the classes' `__init__` rather than the module-level names is
deliberate: `from moomoo import OpenQuoteContext` binds a module's own
reference at import time, so patching `moomoo.OpenQuoteContext` would miss
every module that imported it that way -- which is all of them.
"""

import pytest


@pytest.fixture(autouse=True)
def _no_live_gateway(monkeypatch):
    """Make constructing a live moomoo context fail loudly."""
    try:
        from moomoo.quote.open_quote_context import OpenQuoteContext
        from moomoo.trade.open_trade_context import OpenTradeContextBase
    except Exception:  # pragma: no cover - SDK absent is fine, nothing to guard
        return

    def refuse(self, *args, **kwargs):
        raise AssertionError(
            f"{type(self).__name__} was constructed in a test. Inject the "
            "context or monkeypatch this module's seam -- the suite never "
            "talks to a live gateway."
        )

    monkeypatch.setattr(OpenQuoteContext, "__init__", refuse)
    monkeypatch.setattr(OpenTradeContextBase, "__init__", refuse)


@pytest.fixture(autouse=True)
def _no_task_scheduler(monkeypatch):
    """A test that enters the app's lifespan must not start the real scheduler.

    It would take the lock on the real tasks.db and start executing whatever
    tasks are enabled there -- archiving, sweeping, writing briefs -- from
    inside a test run.
    """
    monkeypatch.setenv("MARKET_LAB_SCHEDULER", "0")

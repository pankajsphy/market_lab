import pandas as pd
import pytest

from market_lab.options.backtest import catalog
from market_lab.options.backtest.packages import PackageStructure, compare_targets, trades_from_frame, validate_trade
from market_lab.options.backtest.synthetic import synthetic_packages

PACKAGE_KEYS = [k for k, s in catalog.STRATEGIES.items() if not s.custom_counts]


@pytest.mark.parametrize("strategy", PACKAGE_KEYS)
def test_every_package_strategy_has_a_valid_synthetic_layout(strategy):
    structure = PackageStructure(strategy)
    quotes, trades, sessions = synthetic_packages(structure, days=3)
    for trade in trades_from_frame(trades, strategy):
        validate_trade(trade, structure)   # strikes and expiries make the named strategy
    assert not quotes.duplicated(["timestamp", "contract"]).any()
    assert (quotes.ask > quotes.bid).all() and (quotes.bid > 0).all()
    summary, ledger = compare_targets(quotes, trades, sessions, structure=structure, targets=(.1,))
    assert set(ledger.status) == {"closed"}


def test_the_synthetic_demo_is_reproducible_and_seeded():
    structure = PackageStructure("iron_condor")
    a, b, c = synthetic_packages(structure, days=2), synthetic_packages(structure, days=2), \
        synthetic_packages(structure, days=2, seed=8)
    pd.testing.assert_frame_equal(a[0], b[0])
    assert not a[0].bid.equals(c[0].bid)


def test_ratio_spreads_keep_their_hand_typed_demo():
    with pytest.raises(ValueError, match="own demo"):
        synthetic_packages(PackageStructure("ratio_spread", option_type="call"))

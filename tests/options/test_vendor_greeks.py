"""Our Black-Scholes against the broker's own Greeks.

The suite cannot open a gateway connection (`tests/conftest.py` enforces
that), so this runs against a recorded chain: inputs and the vendor's outputs
frozen together. **That fixture does not go stale.** It stays a valid test of
our arithmetic however far the market moves, and re-recording it routinely
would only turn a deterministic test into a flaky one. Capture a new one with
`scripts/check_option_greeks.py <SYM> --record`, and only to cover a
convention this does not already exercise.

Tolerances are per Greek, on that Greek's own scale. A delta and a theta are
not comparable numbers and a single shared tolerance would be either
meaningless for one or unreachable for the other.
"""

import datetime as dt
import json
import statistics
from pathlib import Path

import pytest

from market_lab.options.binomial import option_price
from market_lab.options.pricing import greeks, implied_vol, price, years_to
from market_lab.portfolio.contracts import parse_option_symbol

FIXTURES = sorted((Path(__file__).resolve().parents[1] / "fixtures" / "options").glob("chain_*.json"))

# Measured, not assumed: `scripts/check_option_greeks.py` fits our Greeks to
# the vendor's at several rates, and 4% minimises the theta deviation by an
# order of magnitude (0.0001 against 0.0006-0.0014 elsewhere). Theta is the
# Greek that actually discriminates -- delta barely moves with the rate on a
# short expiry.
VENDOR_RATE = 0.04


@pytest.fixture(scope="module", params=[f.name for f in FIXTURES])
def snapshot(request):
    if not FIXTURES:
        pytest.skip("no recorded chain; run scripts/check_option_greeks.py --record")
    path = next(f for f in FIXTURES if f.name == request.param)
    return json.loads(path.read_text())


def _ours(row: dict, snapshot: dict):
    contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
    t = years_to(contract.expiry, as_of=dt.date.fromisoformat(snapshot["as_of"]))
    sigma = float(row["option_implied_volatility"]) / 100.0
    return greeks(snapshot["spot"], contract.strike, t, VENDOR_RATE, 0.0, sigma, contract.right)


def _deviations(snapshot: dict, name: str) -> list[float]:
    out = []
    for row in snapshot["contracts"]:
        vendor = row.get(f"option_{name}")
        if vendor is not None:
            out.append(abs(float(vendor) - getattr(_ours(row, snapshot), name)))
    return out


def test_the_fixture_carries_the_spot_its_greeks_were_computed_against(snapshot):
    """Without it nothing here is checkable -- every Greek is a derivative
    at a particular underlying price, and `chain()` does not return one."""
    assert snapshot["spot"] > 0
    assert snapshot["contracts"]


def test_feeding_the_vendors_own_volatility_reproduces_its_delta(snapshot):
    """The headline check. Same inputs, same model family, so a disagreement
    is ours -- subject to the early-exercise caveat below."""
    deviations = _deviations(snapshot, "delta")

    assert statistics.median(deviations) < 0.01
    assert max(deviations) < 0.05


def test_gamma_and_vega_agree_on_their_own_scales(snapshot):
    """Both are small numbers, so an absolute tolerance is the honest test --
    a relative one on a near-zero vega fails for no reason."""
    assert statistics.median(_deviations(snapshot, "gamma")) < 0.005
    assert statistics.median(_deviations(snapshot, "vega")) < 0.005


def test_theta_agrees_which_is_what_pins_the_rate(snapshot):
    """Theta is the Greek most sensitive to the discount rate, which is how
    the vendor's unstated rate was identified at all."""
    assert statistics.median(_deviations(snapshot, "theta")) < 0.002


def test_a_wrong_rate_fits_the_vendor_worse(snapshot):
    """Proves the rate above was measured rather than guessed: if any rate
    fit equally well this assertion would fail, and the 4% would be
    arbitrary."""
    def median_theta_at(rate: float) -> float:
        out = []
        for row in snapshot["contracts"]:
            vendor = row.get("option_theta")
            if vendor is None:
                continue
            contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
            t = years_to(contract.expiry, as_of=dt.date.fromisoformat(snapshot["as_of"]))
            sigma = float(row["option_implied_volatility"]) / 100.0
            ours = greeks(snapshot["spot"], contract.strike, t, rate, 0.0, sigma, contract.right)
            out.append(abs(float(vendor) - ours.theta))
        return statistics.median(out)

    assert median_theta_at(VENDOR_RATE) < median_theta_at(0.0)


def test_the_volatility_that_made_the_mid_is_recoverable(snapshot):
    """Round-tripping the broker's own quote through our solver. Failures
    here are the stale-price diagnostic the simulator wants anyway, so the
    threshold is a fraction rather than all of them."""
    recovered = unreachable = 0
    for row in snapshot["contracts"]:
        bid, ask = row.get("bid_price"), row.get("ask_price")
        if not (bid and ask):
            continue
        contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
        t = years_to(contract.expiry, as_of=dt.date.fromisoformat(snapshot["as_of"]))
        iv = implied_vol((bid + ask) / 2, snapshot["spot"], contract.strike,
                         t, VENDOR_RATE, 0.0, contract.right)
        if iv is None:
            unreachable += 1
        elif abs(iv * 100 - float(row["option_implied_volatility"])) < 5.0:
            recovered += 1

    total = recovered + unreachable
    assert total > 10, "fixture should carry enough quoted contracts to be meaningful"
    assert recovered / total > 0.8


# ------------------------------------------- the American correction, measured
def _quoted_puts(snapshot: dict, *, deep: bool):
    """Put rows with a real two-sided quote, optionally only the deep ITM ones."""
    for row in snapshot["contracts"]:
        contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
        iv = float(row.get("option_implied_volatility") or 0.0) / 100.0
        bid, ask = row.get("bid_price"), row.get("ask_price")
        if contract.right != "P" or iv <= 0 or not (bid and ask):
            continue
        if deep and (contract.strike - snapshot["spot"]) / snapshot["spot"] <= 0.10:
            continue
        yield contract, iv, (bid + ask) / 2.0


def test_the_american_correction_shrinks_the_gap_on_the_vendors_own_puts(snapshot):
    """The acceptance test for `binomial`, against recorded quotes.

    The fixture is nine days from expiry, where the early-exercise premium is
    at its smallest -- so this is the *weakest* case for the correction, which
    is what makes it a fair test rather than a flattering one. Even here it
    cuts the deep in-the-money put error several-fold. The live book that
    motivated the module was a month further out and showed 45 cents; the
    premium grows with time to expiry, so a short-dated fixture cannot
    reproduce that figure and is not expected to.
    """
    as_of = dt.date.fromisoformat(snapshot["as_of"])
    european_err, corrected_err = [], []

    for contract, iv, mid in _quoted_puts(snapshot, deep=True):
        args = (snapshot["spot"], contract.strike,
                years_to(contract.expiry, as_of=as_of), VENDOR_RATE, 0.0, iv, "P")
        european_err.append(abs(price(*args) - mid))
        corrected_err.append(abs(option_price(*args) - mid))

    if not european_err:
        pytest.skip("this fixture has no deep in-the-money puts")
    assert statistics.median(corrected_err) < statistics.median(european_err) / 2


def test_the_correction_only_ever_moves_a_put_price_up(snapshot):
    """It is a premium for a right the holder gains, so it cannot be
    negative. A sign error here would show as the correction making the fit
    worse rather than better, which is easy to miss in a median."""
    as_of = dt.date.fromisoformat(snapshot["as_of"])

    for contract, iv, _ in _quoted_puts(snapshot, deep=False):
        args = (snapshot["spot"], contract.strike,
                years_to(contract.expiry, as_of=as_of), VENDOR_RATE, 0.0, iv, "P")
        assert option_price(*args) >= price(*args)


def test_the_correction_leaves_every_call_bit_identical(snapshot):
    """Not merely close: calls take the closed-form branch and never reach the
    tree, so any difference at all would mean the gate had drifted."""
    as_of = dt.date.fromisoformat(snapshot["as_of"])
    checked = 0

    for row in snapshot["contracts"]:
        contract = parse_option_symbol(str(row["code"]).split(".", 1)[-1])
        iv = float(row.get("option_implied_volatility") or 0.0) / 100.0
        if contract.right != "C" or iv <= 0:
            continue
        args = (snapshot["spot"], contract.strike,
                years_to(contract.expiry, as_of=as_of), VENDOR_RATE, 0.0, iv, "C")
        assert option_price(*args) == price(*args)
        checked += 1

    assert checked > 10

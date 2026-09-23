"""The simulator's route layer.

The engine is tested exhaustively in `tests/options/`; what matters here is
the envelope -- coverage, refusals with reasons, and the assumptions block
that must never be quietly dropped.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from market_lab.dashboard_api import options_sim_routes as sim
from market_lab.dashboard_api.app import app

client = TestClient(app)


def _row(strike: float, right: str, **over) -> dict:
    row = {
        "code": f"US.NFLX261002{right}{int(strike * 1000)}",
        "option_type": "PUT" if right == "P" else "CALL",
        "option_strike_price": strike, "bid_price": 0.36, "ask_price": 0.38,
        "last_price": 0.37, "option_implied_volatility": 31.8,
        "option_delta": -0.18, "option_contract_multiplier": 100.0, "volume": 900,
    }
    row.update(over)
    return row


@pytest.fixture
def chain(monkeypatch):
    """A chain and a spot, with no gateway anywhere near it."""
    def _install(rows):
        monkeypatch.setattr(
            "market_lab.data.moomoo_options.chain", lambda ctx, code, expiry: pd.DataFrame(rows)
        )

        class _Ctx:
            def get_market_snapshot(self, codes):
                return 0, pd.DataFrame([{"last_price": 72.16}])

        monkeypatch.setattr(sim, "_quote", lambda: _Ctx())

    return _install


def _evaluate(**body):
    payload = {"symbol": "NFLX", "expiry": "2026-10-02", **body}
    return client.post("/api/options/sim/evaluate", json=payload)


def test_a_spread_returns_the_curve_and_the_exact_answers(chain):
    chain([_row(70, "P", bid_price=0.58, ask_price=0.60),
           _row(67, "P", bid_price=0.14, ask_price=0.16)])

    body = _evaluate(legs=[
        {"code": "US.NFLX261002P70000", "quantity": 1},
        {"code": "US.NFLX261002P67000", "quantity": -1},
    ]).json()

    assert body["net_cost"] == pytest.approx(44.0)
    assert body["breakevens"] == pytest.approx([69.56])
    assert body["max_gain"] == pytest.approx(256.0)   # width 300 - debit 44
    assert body["max_loss"] == pytest.approx(-44.0)
    assert len(body["prices"]) == len(body["expiry_pnl"]) > 50


def test_every_successful_response_states_its_assumptions(chain):
    """Every number below the expiry curve rests on a choice that moves it.
    A response that stopped saying so would look identical, which is exactly
    why this is asserted rather than trusted.
    """
    chain([_row(70, "P")])

    body = _evaluate(legs=[{"code": "US.NFLX261002P70000", "quantity": 1}]).json()
    assumptions = body["assumptions"]

    assert assumptions["price_basis"] == "mid"
    # The model is named, and so is where its rate came from.
    assert "Black-Scholes" in assumptions["model"]
    assert "American" in assumptions["model"]      # and its known limitation
    assert "fitted" in assumptions["rate_source"]
    # The measure is named, because "chance of profit" invites reading it as
    # a forecast and it is not one.
    assert "not a forecast" in assumptions["measure"]
    # And the expiry curve is still declared model-free, which is the one
    # thing here that needs no assumption at all.
    assert "no model" in assumptions["expiry_curve"]


def test_a_leg_without_a_usable_volatility_keeps_the_exact_curve(chain):
    """An untraded strike reports a vendor IV of zero. Borrowing the chain's
    average for the one contract nobody will quote would invent a price --
    so the before-expiry curve is dropped and the expiry curve, which needs
    no volatility, is kept.
    """
    chain([_row(70, "P", option_implied_volatility=0.0)])

    body = _evaluate(legs=[{"code": "US.NFLX261002P70000", "quantity": 1}]).json()

    assert body["expiry_pnl"]            # exact arithmetic, unaffected
    assert body["target_pnl"] is None
    assert any("no usable implied volatility" in w for w in body["warnings"])


def test_an_asx_symbol_is_answered_not_refused():
    """No AU options feed on this account. 200 with a reason, never a 4xx."""
    resp = client.post("/api/options/sim/evaluate", json={
        "symbol": "ZIP.AX", "expiry": "2026-10-02",
        "legs": [{"code": "x", "quantity": 1}],
    })

    assert resp.status_code == 200
    assert resp.json()["covered"] is False
    assert resp.json()["detail"]


def test_a_leg_that_is_not_in_the_chain_is_refused_by_name(chain):
    """Building from real rows is the whole safety property -- a code that is
    not in this expiry's chain is a bug, not something to price anyway."""
    chain([_row(70, "P")])

    resp = _evaluate(legs=[{"code": "US.NFLX261002P99000", "quantity": 1}])

    assert resp.status_code == 400
    assert "not in NFLX's 2026-10-02 chain" in resp.json()["detail"]


def test_the_natural_basis_costs_more_than_the_mid(chain):
    """Crossing the spread on every leg is what opening actually costs."""
    chain([_row(70, "P", bid_price=0.50, ask_price=0.70)])
    legs = [{"code": "US.NFLX261002P70000", "quantity": 1}]

    mid = _evaluate(legs=legs, price_basis="mid").json()["net_cost"]
    natural = _evaluate(legs=legs, price_basis="natural").json()["net_cost"]

    assert mid == pytest.approx(60.0)
    assert natural == pytest.approx(70.0)


def test_a_wide_spread_is_warned_about(chain):
    chain([_row(70, "P", bid_price=0.10, ask_price=0.50)])

    body = _evaluate(legs=[{"code": "US.NFLX261002P70000", "quantity": 1}]).json()

    assert any("not knowable" in w for w in body["warnings"])


def test_an_unknown_price_basis_is_refused(chain):
    chain([_row(70, "P")])

    resp = _evaluate(legs=[{"code": "US.NFLX261002P70000", "quantity": 1}],
                     price_basis="whatever")

    assert resp.status_code == 400


def test_a_stock_leg_prices_off_spot_so_covered_calls_work(chain):
    chain([_row(75, "C", option_type="CALL", bid_price=1.40, ask_price=1.60)])

    body = _evaluate(legs=[
        {"kind": "stock", "quantity": 100},
        {"code": "US.NFLX261002C75000", "quantity": -1},
    ]).json()

    # 100 shares at spot 72.16, less the 150 credit.
    assert body["net_cost"] == pytest.approx(72.16 * 100 - 150.0)
    assert body["unbounded_up"] is False

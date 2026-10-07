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
        "code": f"US.NFLX991002{right}{int(strike * 1000)}",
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


# **A far-future expiry on purpose.** These contracts used to expire
# 2026-10-02, and on that morning `test_a_leg_without_a_usable_volatility...`
# began failing: `years_to` returned 0.0, so the route took its
# expired-contract branch and never emitted the warning the test asserts. The
# test was fine; the fixture had a shelf life. A date no run will reach keeps
# the time-to-expiry positive forever, which is what every test here actually
# needs.
def _evaluate(**body):
    payload = {"symbol": "NFLX", "expiry": "2099-10-02", **body}
    return client.post("/api/options/sim/evaluate", json=payload)


def test_a_spread_returns_the_curve_and_the_exact_answers(chain):
    chain([_row(70, "P", bid_price=0.58, ask_price=0.60),
           _row(67, "P", bid_price=0.14, ask_price=0.16)])

    body = _evaluate(legs=[
        {"code": "US.NFLX991002P70000", "quantity": 1},
        {"code": "US.NFLX991002P67000", "quantity": -1},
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

    body = _evaluate(legs=[{"code": "US.NFLX991002P70000", "quantity": 1}]).json()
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

    body = _evaluate(legs=[{"code": "US.NFLX991002P70000", "quantity": 1}]).json()

    assert body["expiry_pnl"]            # exact arithmetic, unaffected
    assert body["target_pnl"] is None
    assert any("no usable implied volatility" in w for w in body["warnings"])


def test_an_asx_symbol_is_answered_not_refused():
    """No AU options feed on this account. 200 with a reason, never a 4xx."""
    resp = client.post("/api/options/sim/evaluate", json={
        "symbol": "ZIP.AX", "expiry": "2099-10-02",
        "legs": [{"code": "x", "quantity": 1}],
    })

    assert resp.status_code == 200
    assert resp.json()["covered"] is False
    assert resp.json()["detail"]


def test_a_leg_that_is_not_in_the_chain_is_refused_by_name(chain):
    """Building from real rows is the whole safety property -- a code that is
    not in this expiry's chain is a bug, not something to price anyway."""
    chain([_row(70, "P")])

    resp = _evaluate(legs=[{"code": "US.NFLX991002P99000", "quantity": 1}])

    assert resp.status_code == 400
    assert "not in NFLX's 2099-10-02 chain" in resp.json()["detail"]


def test_the_natural_basis_costs_more_than_the_mid(chain):
    """Crossing the spread on every leg is what opening actually costs."""
    chain([_row(70, "P", bid_price=0.50, ask_price=0.70)])
    legs = [{"code": "US.NFLX991002P70000", "quantity": 1}]

    mid = _evaluate(legs=legs, price_basis="mid").json()["net_cost"]
    natural = _evaluate(legs=legs, price_basis="natural").json()["net_cost"]

    assert mid == pytest.approx(60.0)
    assert natural == pytest.approx(70.0)


def test_a_wide_spread_is_warned_about(chain):
    chain([_row(70, "P", bid_price=0.10, ask_price=0.50)])

    body = _evaluate(legs=[{"code": "US.NFLX991002P70000", "quantity": 1}]).json()

    assert any("not knowable" in w for w in body["warnings"])


def test_an_unknown_price_basis_is_refused(chain):
    chain([_row(70, "P")])

    resp = _evaluate(legs=[{"code": "US.NFLX991002P70000", "quantity": 1}],
                     price_basis="whatever")

    assert resp.status_code == 400


def test_a_stock_leg_prices_off_spot_so_covered_calls_work(chain):
    chain([_row(75, "C", option_type="CALL", bid_price=1.40, ask_price=1.60)])

    body = _evaluate(legs=[
        {"kind": "stock", "quantity": 100},
        {"code": "US.NFLX991002C75000", "quantity": -1},
    ]).json()

    # 100 shares at spot 72.16, less the 150 credit.
    assert body["net_cost"] == pytest.approx(72.16 * 100 - 150.0)
    assert body["unbounded_up"] is False


# ------------------------------------------------------------ paper trading
@pytest.fixture
def paper(tmp_path, monkeypatch):
    from market_lab.options.marks_db import OptionMarksDB
    from market_lab.options.paper_db import PaperDB

    db = PaperDB(db_path=str(tmp_path / "paper.db"))
    marks = OptionMarksDB(db_path=str(tmp_path / "marks.db"))
    monkeypatch.setattr(sim, "_paper_db", lambda: db)
    monkeypatch.setattr(sim, "_marks_db", lambda: marks)
    return db, marks


def test_a_paper_position_freezes_the_prices_it_was_opened_at(chain, paper):
    """Recorded at real quotes so it is evidence later rather than a
    remembered intention."""
    chain([_row(70, "P", bid_price=0.58, ask_price=0.60)])

    body = client.post("/api/options/sim/paper", json={
        "name": "test", "symbol": "NFLX", "expiry": "2099-10-02",
        "legs": [{"code": "US.NFLX991002P70000", "quantity": 1}],
    }).json()

    assert body["net_cost"] == pytest.approx(59.0)
    assert body["spot_at_open"] == pytest.approx(72.16)
    assert body["rate_at_open"] == pytest.approx(0.04)
    assert body["legs"][0]["entry_price"] == pytest.approx(0.59)


def test_reading_the_paper_book_never_touches_the_gateway(paper, monkeypatch):
    """The lesson `_option_holdings` learned the hard way: marks come from
    the archive, so a page load costs nothing and cannot trip a rate limit."""
    def _never():
        raise AssertionError("listing paper positions must not call the gateway")

    monkeypatch.setattr(sim, "_quote", _never)
    db, _ = paper
    db.open_position(name="x", symbol="NFLX", net_cost=59.0,
                     legs=[{"code": "US.NFLX991002P70000", "quantity": 1,
                            "price": 0.59, "multiplier": 100}])

    assert client.get("/api/options/sim/paper").status_code == 200


def test_the_books_p_and_l_carries_the_archives_own_freshness(paper):
    """A stale archive means every value in the list is stale too, and
    nothing else on the page would say so."""
    db, _ = paper
    db.open_position(name="x", symbol="NFLX", net_cost=59.0,
                     legs=[{"code": "US.NFLX991002P70000", "quantity": 1,
                            "price": 0.59, "multiplier": 100}])

    body = client.get("/api/options/sim/paper").json()

    assert "archive" in body
    assert body["archive"]["stale"] is True      # nothing archived in this fixture


def test_a_hypothesis_can_be_deleted(paper):
    db, _ = paper
    position_id = db.open_position(name="x", symbol="NFLX", net_cost=59.0,
                                   legs=[{"code": "US.NFLX991002P70000", "quantity": 1,
                                          "price": 0.59, "multiplier": 100}])

    assert client.delete(f"/api/options/sim/paper/{position_id}").status_code == 200
    assert client.delete(f"/api/options/sim/paper/{position_id}").status_code == 404


def test_an_asx_symbol_cannot_be_paper_traded_either(paper):
    resp = client.post("/api/options/sim/paper", json={
        "name": "x", "symbol": "ZIP.AX", "expiry": "2099-10-02",
        "legs": [{"code": "x", "quantity": 1}],
    })

    assert resp.status_code == 200
    assert resp.json()["covered"] is False


# ------------------------------------------------------- the archive refresh
def _finish(timeout: float = 60.0) -> None:
    """Wait for the refresh thread rather than poll against a clock.

    A two-second poll budget passed on its own and failed once inside the full
    suite; the overrun was never explained, most likely thread scheduling
    under load. Rather than widen the budget -- which would equally hide a
    real hang -- the wait is made deterministic. The timeout here is a
    backstop, not a schedule.
    """
    thread = sim._refresh_thread
    assert thread is not None, "no refresh was started"
    thread.join(timeout)
    assert not thread.is_alive(), f"refresh did not finish within {timeout}s"


@pytest.fixture
def archive(tmp_path, monkeypatch):
    """An empty archive the refresh route will write into."""
    from market_lab.options.marks_db import OptionMarksDB

    db = OptionMarksDB(db_path=str(tmp_path / "marks.db"))
    monkeypatch.setattr("market_lab.options.marks_db.OptionMarksDB",
                        lambda *a, **k: db)
    monkeypatch.setattr("market_lab.options.marks_db.DEFAULT_EXPORT_DIR",
                        tmp_path / "export")
    sim._refresh.clear()
    sim._refresh.update(status="idle")
    return db


def test_the_refresh_job_reports_what_it_archived(archive, monkeypatch):
    """The route and `scripts/refresh_option_marks.py` are two doors onto one
    engine, so this checks the envelope, not the download."""
    from market_lab.options.archive import RefreshResult

    monkeypatch.setattr(
        "market_lab.options.archive.refresh",
        lambda *a, **k: RefreshResult(as_of="2026-09-23", rows=42,
                                      by_symbol={"NFLX": 42}, notes=["a note"]),
    )

    assert client.post("/api/options/sim/marks/refresh", json={}).json()["status"] == "running"

    _finish()
    job = client.get("/api/options/sim/marks/refresh").json()

    assert job["status"] == "done"
    assert job["rows"] == 42 and job["by_symbol"] == {"NFLX": 42}
    assert job["notes"] == ["a note"]


def test_a_failed_download_does_not_take_the_api_process_with_it(archive, monkeypatch):
    def explode(*a, **k):
        raise RuntimeError("gateway is not running")

    monkeypatch.setattr("market_lab.options.archive.refresh", explode)
    client.post("/api/options/sim/marks/refresh", json={})

    _finish()
    job = client.get("/api/options/sim/marks/refresh").json()

    assert job["status"] == "failed"
    assert "gateway is not running" in job["error"]
    # And the API is still answering.
    assert client.get("/api/options/sim/marks/status").status_code == 200


def test_two_refreshes_at_once_are_refused(archive, monkeypatch):
    """A few dozen paced gateway calls against a shared limit; a second run
    would only make both slower and risk the limiter refusing for the charts."""
    monkeypatch.setitem(sim._refresh, "status", "running")

    assert client.post("/api/options/sim/marks/refresh", json={}).status_code == 409


def test_the_status_route_names_a_symbol_that_dropped_out(archive):
    """The quiet failure: the run kept happening, the row count kept rising,
    and one ticker stopped having a history."""
    import datetime as dt

    for day, symbols in (("2026-09-21", ("NFLX", "AAPL")), ("2026-09-22", ("NFLX",))):
        for symbol in symbols:
            archive.record([{
                "code": f"US.{symbol}991002C100000", "symbol": symbol,
                "expiry": "2099-10-02", "right": "C", "strike": 100.0,
                "last_price": 1.1, "underlying_spot": 100.0,
            }], as_of=dt.date.fromisoformat(day))

    body = client.get("/api/options/sim/marks/status").json()

    assert body["dropped_symbols"] == ["AAPL"]
    assert any(g["definite"] and g["symbol"] == "AAPL" for g in body["gaps"])


def test_an_empty_archive_says_what_to_run(archive):
    body = client.get("/api/options/sim/marks/status").json()

    assert body["rows"] == 0 and body["gaps"] == []
    assert "refresh_option_marks.py" in body["detail"]

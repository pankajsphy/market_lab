"""With OpenD stopped, every gateway call must fail at once rather than wait out
the SDK's retries -- a US brief used to spend over ten minutes doing that."""

import socket
import time

import pytest
from fastapi import HTTPException

from market_lab.data import gateway


@pytest.fixture(autouse=True)
def _fresh():
    gateway.forget()
    yield
    gateway.forget()


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]   # released on close, so nothing listens there


def test_a_listening_port_is_reachable_and_a_closed_one_is_not():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        assert gateway.reachable("127.0.0.1", server.getsockname()[1])
    assert not gateway.reachable("127.0.0.1", _closed_port())


def test_the_answer_is_cached_so_a_burst_of_calls_costs_one_probe(monkeypatch):
    probes = []
    monkeypatch.setattr(gateway.socket, "create_connection", lambda *a, **k: probes.append(1) or (_ for _ in ()).throw(OSError()))
    for _ in range(5):
        assert not gateway.reachable("127.0.0.1", 1)
    assert len(probes) == 1


def test_a_down_gateway_fails_fast_in_the_client():
    from market_lab.data.moomoo_client import MoomooClient

    started = time.monotonic()
    with pytest.raises(gateway.GatewayUnavailable, match="not running"):
        MoomooClient(host="127.0.0.1", port=_closed_port()).connect()
    assert time.monotonic() - started < 2


def test_a_down_gateway_is_a_503_in_the_routes(monkeypatch):
    from market_lab.dashboard_api import moomoo_routes

    monkeypatch.setattr(moomoo_routes, "_PORT", _closed_port())
    with pytest.raises(HTTPException) as caught:
        moomoo_routes._quote()
    assert caught.value.status_code == 503 and "not running" in caught.value.detail

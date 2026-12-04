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

    a, b = _closed_port(), _closed_port()
    monkeypatch.setattr(gateway, "endpoints", lambda: [("127.0.0.1", a), ("127.0.0.1", b)])
    with pytest.raises(HTTPException) as caught:
        moomoo_routes._quote()
    assert caught.value.status_code == 503 and "not running" in caught.value.detail
    assert str(a) in caught.value.detail and str(b) in caught.value.detail


# ------------------------------------------------- market-data fallback


@pytest.fixture
def no_env_file(monkeypatch, tmp_path):
    """Endpoints from the test's environment only, never the real .env."""
    monkeypatch.setattr(gateway, "_ENV_FILE", tmp_path / "missing.env")
    for key in list(__import__("os").environ):
        if key.startswith(("MOOMOO_OPEND_HOST", "MOOMOO_OPEND_PORT")):
            monkeypatch.delenv(key)


def test_endpoints_list_the_default_first_then_each_owner(monkeypatch, no_env_file):
    monkeypatch.setenv("MOOMOO_OPEND_PORT_SHIVANI", "11112")
    monkeypatch.setenv("MOOMOO_OPEND_PORT_ALEX", "11113")
    monkeypatch.setenv("MOOMOO_OPEND_HOST_ALEX", "10.0.0.5")
    assert gateway.endpoints() == [("127.0.0.1", 11111), ("10.0.0.5", 11113), ("127.0.0.1", 11112)]


def test_endpoints_read_only_gateway_keys_from_dotenv(monkeypatch, no_env_file, tmp_path):
    env = tmp_path / ".env"
    env.write_text("MOOMOO_TRADE_PASSWORD_MD5=secret\nMOOMOO_OPEND_PORT_SHIVANI=11112\n")
    monkeypatch.setattr(gateway, "_ENV_FILE", env)
    before = dict(__import__("os").environ)
    assert gateway.endpoints() == [("127.0.0.1", 11111), ("127.0.0.1", 11112)]
    assert dict(__import__("os").environ) == before   # nothing from the file is loaded into the environment


def test_market_data_falls_back_to_a_gateway_that_is_up(monkeypatch, no_env_file):
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        up = server.getsockname()[1]
        monkeypatch.setenv("MOOMOO_OPEND_PORT", str(_closed_port()))
        monkeypatch.setenv("MOOMOO_OPEND_PORT_SHIVANI", str(up))
        assert gateway.quote_endpoint() == ("127.0.0.1", up)
        assert gateway.require_quote() == ("127.0.0.1", up)


def test_the_default_is_preferred_when_both_are_up(monkeypatch, no_env_file):
    with socket.socket() as a, socket.socket() as b:
        for s in (a, b):
            s.bind(("127.0.0.1", 0))
            s.listen()
        monkeypatch.setenv("MOOMOO_OPEND_PORT", str(a.getsockname()[1]))
        monkeypatch.setenv("MOOMOO_OPEND_PORT_SHIVANI", str(b.getsockname()[1]))
        assert gateway.quote_endpoint()[1] == a.getsockname()[1]


def test_with_nothing_up_the_default_is_named(monkeypatch, no_env_file):
    port = _closed_port()
    monkeypatch.setenv("MOOMOO_OPEND_PORT", str(port))
    assert gateway.quote_endpoint() == ("127.0.0.1", port)
    with pytest.raises(gateway.GatewayUnavailable, match=str(port)):
        gateway.require_quote()


def test_the_client_resolves_the_gateway_on_every_connect(monkeypatch):
    from market_lab.data import moomoo_client

    picks = iter([("127.0.0.1", 1), ("127.0.0.1", 2)])
    monkeypatch.setattr(gateway, "require_quote", lambda: next(picks))
    monkeypatch.setattr(moomoo_client, "OpenQuoteContext", lambda host, port: type("C", (), {"close": lambda self: None})())
    client = moomoo_client.MoomooClient()
    client.connect()
    first = client.port
    client.close()
    client.connect()
    assert (first, client.port) == (1, 2)

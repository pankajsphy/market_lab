"""Is the OpenD gateway there at all? Asked before anything talks to it.

The moomoo SDK does not fail when OpenD is down: a context keeps retrying the
connection in the background, and a request made through it waits for its own
timeout -- or longer -- before giving up. One Claude brief gathers a dozen
blocks, most of them through the gateway, so with OpenD stopped a US brief
spent more than ten minutes collecting timeouts before the model saw a word
(measured 2026-11-23), and the scheduled brief task sat on one ticker for as
long.

A plain TCP connect to the port answers in milliseconds either way. It is
cached for a few seconds so a burst of calls costs one probe, and it only
says the port is listening -- not that OpenD is logged in, which the SDK
still reports in its own way.

**Market data falls back to any OpenD that is up.** Quotes, bars and option
chains do not depend on whose account is logged in, so `quote_endpoint` tries
the default gateway (MOOMOO_OPEND_HOST/PORT, else 127.0.0.1:11111) and then
each owner's (MOOMOO_OPEND_PORT_<NAME>), in that order. With Pankaj's login
expired and Shivani's OpenD running, charts and the screener keep working.
Account data never falls back: an owner's holdings come only from that
owner's gateway (`dashboard_api.moomoo_routes._trade`).
"""

from __future__ import annotations

import os
import socket
import threading
import time
from pathlib import Path

_TTL_SECONDS = 5.0
_PROBE_TIMEOUT = 0.5
_cache: dict[tuple[str, int], tuple[float, bool]] = {}
_lock = threading.Lock()


class GatewayUnavailable(RuntimeError):
    """OpenD is not listening; the request was not attempted."""


def reachable(host: str, port: int) -> bool:
    key = (host, int(port))
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _TTL_SECONDS:
            return hit[1]
    try:
        with socket.create_connection(key, timeout=_PROBE_TIMEOUT):
            up = True
    except OSError:
        up = False
    with _lock:
        _cache[key] = (time.monotonic(), up)
    return up


def require(host: str, port: int) -> None:
    if not reachable(host, port):
        raise GatewayUnavailable(f"OpenD is not running at {host}:{port} -- start it to use moomoo data")


_PREFIXES = ("MOOMOO_OPEND_HOST", "MOOMOO_OPEND_PORT")
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


def _settings() -> dict[str, str]:
    """Gateway host/port settings from the environment, or from .env when it was never loaded.

    Only the host and port keys are read from the file -- never the secrets
    beside them -- and nothing is written into os.environ.
    """
    env = {k: v for k, v in os.environ.items() if k.startswith(_PREFIXES) and v}
    if not any(k.startswith("MOOMOO_OPEND_PORT_") for k in env) and _ENV_FILE.exists():
        try:
            from dotenv import dotenv_values

            env = {**{k: v for k, v in dotenv_values(_ENV_FILE).items() if k.startswith(_PREFIXES) and v}, **env}
        except Exception:
            pass
    return env


def endpoints() -> list[tuple[str, int]]:
    """Every configured gateway, the default first, then each owner's by name."""
    env = _settings()
    host = env.get("MOOMOO_OPEND_HOST", "127.0.0.1")
    out: list[tuple[str, int]] = []

    def add(h: str, port: str) -> None:
        try:
            ep = (h, int(port))
        except ValueError:
            return
        if ep not in out:
            out.append(ep)

    add(host, env.get("MOOMOO_OPEND_PORT", "11111"))
    for key in sorted(k for k in env if k.startswith("MOOMOO_OPEND_PORT_")):
        name = key[len("MOOMOO_OPEND_PORT_"):]
        add(env.get(f"MOOMOO_OPEND_HOST_{name}", host), env[key])
    return out


def quote_endpoint() -> tuple[str, int]:
    """The first gateway that is listening, for market data; the default when none is."""
    eps = endpoints()
    return next((ep for ep in eps if reachable(*ep)), eps[0])


def require_quote() -> tuple[str, int]:
    """`quote_endpoint`, or GatewayUnavailable naming every gateway tried."""
    eps = endpoints()
    for ep in eps:
        if reachable(*ep):
            return ep
    tried = ", ".join(f"{h}:{p}" for h, p in eps)
    raise GatewayUnavailable(f"OpenD is not running at {tried} -- start it to use moomoo data")


def forget() -> None:
    """Drop cached answers (tests; or right after starting OpenD)."""
    with _lock:
        _cache.clear()

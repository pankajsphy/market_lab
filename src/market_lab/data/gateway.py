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
"""

from __future__ import annotations

import socket
import threading
import time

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


def forget() -> None:
    """Drop cached answers (tests; or right after starting OpenD)."""
    with _lock:
        _cache.clear()

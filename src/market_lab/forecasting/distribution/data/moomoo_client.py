"""Quote-only client adapted from market_lab.data.moomoo_client.

Preserves context management, US codes, QFQ/RTH and date-indexed frames.
Adds complete pagination, bounded retry, and a single rate-limited context.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import importlib
import socket
import time

import pandas as pd

from market_lab.data.moomoo_limits import limiter, is_rate_limited
from .storage import validate_bars, save_csv, save_json, stamp
from market_lab.data import moomoo_options


class PacedContext:
    def __init__(self, ctx):
        self.ctx = ctx

    def __getattr__(self, name):
        fn = getattr(self.ctx, name)
        if not callable(fn):
            return fn
        family = "kline" if name == "request_history_kline" else (
            "snapshot" if name == "get_market_snapshot" else "options")

        def call(*args, **kwargs):
            for attempt in range(2):
                limiter(family).acquire()
                reply = fn(*args, **kwargs)
                if reply[0] == 0 or not is_rate_limited(reply[1]) or attempt:
                    return reply
                time.sleep(30.5)
            raise AssertionError("unreachable")
        return call


class MoomooClient:
    def __init__(self, host="127.0.0.1", port=11111, *, context_factory=None, sdk=None):
        self.host, self.port = host, port
        self.quote_ctx = None
        self._factory, self._sdk = context_factory, sdk

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *args):
        self.close()

    def connect(self):
        if self.quote_ctx is not None:
            return
        if self._factory is None:
            try:
                with socket.create_connection((self.host, self.port), timeout=3):
                    pass
            except OSError as exc:
                raise RuntimeError(f"OpenD is not reachable at {self.host}:{self.port}. Start the market_lab gateway.") from exc
            try:
                self._sdk = importlib.import_module("moomoo")
            except ModuleNotFoundError as exc:
                raise RuntimeError("Install the moomoo extra: pip install -e '.[moomoo]'") from exc
            self._factory = self._sdk.OpenQuoteContext
        self.quote_ctx = self._factory(host=self.host, port=self.port)

    def close(self):
        if self.quote_ctx is not None:
            self.quote_ctx.close()
            self.quote_ctx = None

    def _require_ctx(self):
        if self.quote_ctx is None:
            raise RuntimeError("Not connected. Use with MoomooClient() as client.")
        return PacedContext(self.quote_ctx)

    def get_historical_klines(self, code, *, start, end, ktype="K_DAY", autype="QFQ",
                              session="rth", max_count=1000):
        if ktype != "K_DAY" or autype != "QFQ" or session != "rth":
            raise ValueError("The forecasting dataset uses QFQ daily regular-session bars.")
        if not 1 <= max_count <= 1000 or start > end:
            raise ValueError("Invalid page size or historical date range.")
        ctx = self._require_ctx()
        key, pages, seen = None, [], set()
        for _ in range(100):
            ret, data, key = ctx.request_history_kline(
                code=code, start=start, end=end, ktype=self._sdk.KLType.K_DAY,
                autype=self._sdk.AuType.QFQ, max_count=max_count, page_req_key=key)
            if ret != 0:
                raise RuntimeError(f"request_history_kline({code}) failed: {data}")
            if data is not None and not data.empty:
                pages.append(data)
            if key is None:
                break
            token = repr(key)
            if token in seen:
                raise RuntimeError("Repeated K-line page key; refusing partial history.")
            seen.add(token)
        else:
            raise RuntimeError("History page limit exceeded; refusing partial history.")
        if not pages:
            raise ValueError(f"No bars returned for {code} between {start} and {end}.")
        frame = pd.concat(pages, ignore_index=True).drop_duplicates("time_key", keep="last")
        return validate_bars(frame)

    def get_market_snapshot(self, codes):
        result = []
        ctx = self._require_ctx()
        for i in range(0, len(codes), 200):
            ret, data = ctx.get_market_snapshot(codes[i:i + 200])
            if ret != 0:
                raise RuntimeError(f"get_market_snapshot failed: {data}")
            if data is not None:
                result.extend(data.to_dict("records"))
        return result


def collect(cfg, codes, *, end=None, price_only=False):
    # Conservatively exclude today's candle, even after close, to avoid partial bars.
    last_complete_date = (datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)).isoformat()
    end = end or last_complete_date
    if end > last_complete_date:
        raise ValueError("Collection excludes the current New York date; request an earlier end date.")
    results = []
    with MoomooClient(cfg["moomoo"]["host"], cfg["moomoo"]["port"]) as client:
        for code in codes:
            folder = cfg["data"]["directory"] / code
            start = cfg["data"]["history_start"]
            bars = client.get_historical_klines(code, start=start, end=end)
            archive = folder / "raw" / stamp()
            save_csv(archive / "bars.csv", bars, index=True)
            save_csv(folder / "bars.csv", bars, index=True)
            info = {"symbol": code, "source": "moomoo", "adjustment": "QFQ", "session": "rth",
                    "requested_start": start, "requested_end": end, "first_session": str(bars.index[0].date()),
                    "last_session": str(bars.index[-1].date()), "bar_count": len(bars),
                    "fetched_at": datetime.now(ZoneInfo("UTC")).isoformat(), "options_status": "not_requested"}
            if not price_only:
                try:
                    history = moomoo_options.underlying_history(client._require_ctx(), code, start, end)
                    if history.empty:
                        raise ValueError("No underlying option history returned.")
                    save_csv(archive / "options_history.csv", history)
                    save_csv(folder / "options_history.csv", history)
                    info["options_status"] = "downloaded"
                    info["options_rows"] = len(history)
                except (RuntimeError, ValueError, AttributeError) as exc:
                    info["options_status"] = "unavailable"
                    info["options_error"] = str(exc)
            save_json(archive / "metadata.json", info)
            save_json(folder / "metadata.json", info)
            results.append(info)
    return results


def snapshot(cfg, codes):
    from .surface import summarize_surface
    saved = []
    now = datetime.now(ZoneInfo("America/New_York")).date()
    d = cfg["data"]
    with MoomooClient(cfg["moomoo"]["host"], cfg["moomoo"]["port"]) as client:
        for code in codes:
            ctx = client._require_ctx()
            spot_records = client.get_market_snapshot([code])
            if not spot_records:
                raise ValueError(f"No underlying quote for {code}.")
            spot = float(spot_records[0]["last_price"])
            if spot <= 0:
                raise ValueError(f"Invalid underlying price for {code}.")
            expiries = [e for e in moomoo_options.expirations(ctx, code)
                        if d["options_min_days_to_expiry"] <= (pd.Timestamp(e).date() - now).days <= d["options_max_days_to_expiry"]]
            frames = []
            for expiry in expiries:
                frame = moomoo_options.chain(ctx, code, expiry)
                if not frame.empty:
                    frame["expiry"] = expiry
                    frames.append(frame)
            if not frames:
                raise ValueError(f"No option contracts returned for {code} in the selected expiry range.")
            frame = pd.concat(frames, ignore_index=True)
            observed = datetime.now(ZoneInfo("UTC")).isoformat()
            frame["observed_at"], frame["underlying"], frame["underlying_price"] = observed, code, spot
            folder = d["directory"] / code
            run = stamp()
            save_csv(folder / "snapshots" / f"{run}.csv", frame)
            summary = summarize_surface(frame, spot, observed)
            save_csv(folder / "surface_features" / f"{run}.csv", pd.DataFrame([summary]))
            saved.append({"symbol": code, "contracts": len(frame), "observed_at": observed,
                          "usable_contracts": summary["usable_contracts"]})
    return saved

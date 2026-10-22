"""SQLite persistence of versioned per-symbol model fits and transition matrices.

Payloads are compressed JSON, never executable pickle. Exact input/settings/code
hashes are required for reuse. Forecast simulations are generated from the fit.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import sqlite3
import zlib

import pandas as pd

from .data.storage import json_safe


class ModelStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS model_fits (
                    fit_key TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    model TEXT NOT NULL,
                    as_of_session TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    settings_json TEXT NOT NULL,
                    feature_names_json TEXT NOT NULL,
                    transition_matrix_json TEXT NOT NULL,
                    fit_kind TEXT NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_model_fits_symbol_date
                    ON model_fits(symbol, model, as_of_session DESC, created_at DESC);
                CREATE VIEW IF NOT EXISTS latest_model_fits AS
                    SELECT * FROM (
                        SELECT *, ROW_NUMBER() OVER (
                            PARTITION BY symbol, model ORDER BY as_of_session DESC, created_at DESC
                        ) AS recency FROM model_fits
                    ) WHERE recency = 1;
            """)

    def connect(self):
        # Connections are explicitly closed by callers, in addition to transactions.
        return _Connection(self.path)

    @staticmethod
    def identity(symbol, model, bars, features, settings):
        digest = hashlib.sha256(json.dumps({"symbol": symbol, "model": model,
                                          "settings": settings, "schema": 1}, sort_keys=True).encode())
        root = Path(__file__).parent
        names = ["model_store.py", "features.py", "models/sequence_paths.py"]
        names.append(f"models/{'dtmc' if model == 'dtmc2' else model}.py")
        for name in names:
            digest.update((root/name).read_bytes())
        # Shared with the rest of market_lab: a change there must invalidate a
        # stored fit just as a change here does.
        from market_lab.core import indicators
        from market_lab.probabilities import regimes
        for module in (indicators, regimes):
            digest.update(Path(module.__file__).read_bytes())
        for frame in (bars, features):
            digest.update(str(list(frame.columns)).encode())
            digest.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
        return digest.hexdigest()

    def get(self, key):
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT payload FROM model_fits WHERE fit_key = ?", (key,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE model_fits SET last_used_at = ? WHERE fit_key = ?", (now, key))
        return json.loads(zlib.decompress(row[0]))

    def put(self, key, *, symbol, model, as_of, settings, artifact, kind="full_fit"):
        now = datetime.now(timezone.utc).isoformat()
        safe = json_safe(artifact)
        payload = zlib.compress(json.dumps(safe, allow_nan=False, separators=(",", ":")).encode(), level=3)
        with self.connect() as conn:
            conn.execute("""INSERT INTO model_fits VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(fit_key) DO UPDATE SET last_used_at=excluded.last_used_at""",
                         (key, symbol, model, as_of, now, now,
                          json.dumps(settings, sort_keys=True, allow_nan=False),
                          json.dumps(safe.get("training", {}).get("active_features", [])),
                          json.dumps(safe["info"]["transition_matrix"], allow_nan=False), kind, payload))

    def get_or_fit(self, *, symbol, model, bars, features, settings, builder):
        key = self.identity(symbol, model, bars, features, settings)
        artifact = self.get(key)
        hit = artifact is not None
        if not hit:
            artifact = builder()
            self.put(key, symbol=symbol, model=model, as_of=str(bars.index[-1].date()), settings=settings, artifact=artifact)
        # This diagnostic is attached to a copy; it is not part of persisted state.
        artifact["info"] = {**artifact["info"], "storage": {"fit_key": key, "cache_hit": hit,
                                                           "as_of_session": str(bars.index[-1].date())}}
        return artifact

    def latest(self, symbols=None):
        query = ("SELECT symbol, model, as_of_session, created_at, last_used_at, fit_key, fit_kind, "
                 "feature_names_json, transition_matrix_json FROM latest_model_fits")
        params = []
        if symbols:
            query += " WHERE symbol IN ("+",".join("?" for _ in symbols)+")"
            params = symbols
        query += " ORDER BY symbol, model"
        with self.connect() as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(row) for row in conn.execute(query, params).fetchall()]
        for row in rows:
            row["features"] = json.loads(row.pop("feature_names_json"))
            row["transition_matrix"] = json.loads(row.pop("transition_matrix_json"))
        return rows


class _Connection:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.connection = sqlite3.connect(self.path, timeout=30)
        self.connection.execute("PRAGMA journal_mode=WAL")
        return self.connection

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.connection.commit()
            else:
                self.connection.rollback()
        finally:
            self.connection.close()

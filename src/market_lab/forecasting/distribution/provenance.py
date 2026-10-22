"""Prevent an HTML forecast from displaying a backtest of different inputs."""
import hashlib
import json
from pathlib import Path

import pandas as pd


def experiment_signature(bars, options, surface, cfg):
    settings = {"forecast": cfg["forecast"], "model": cfg["model"],
                "backtest": cfg["backtest"], "calibration": cfg.get("calibration", {}),
                "sequence_model": cfg.get("dtmc" if cfg["forecast"]["model"] == "dtmc2" else cfg["forecast"]["model"], {}),
                "data": {k:v for k,v in cfg["data"].items() if k != "directory"}, "engine_version": 3}
    digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode())
    # Invalidate stored evidence after changes to producers, features or scoring.
    root = Path(__file__).parent
    for name in ("engine.py", "features.py", "calibration.py", "backtest.py", "provenance.py",
                 "models/analog.py", "models/markov.py", "models/distribution.py",
                 "models/dtmc.py", "models/hmm.py", "models/sequence_paths.py", "model_store.py"):
        digest.update((root / name).read_bytes())
    # Shared with the rest of market_lab now, so a change there (an RSI
    # convention, the regime classifier) invalidates stored evidence too.
    from market_lab.core import indicators
    from market_lab.probabilities import regimes
    for module in (indicators, regimes):
        digest.update(Path(module.__file__).read_bytes())
    for frame in (bars, options, surface):
        if frame is None:
            digest.update(b"missing")
        else:
            digest.update(str(list(frame.columns)).encode())
            digest.update(pd.util.hash_pandas_object(frame, index=True).to_numpy().tobytes())
    return digest.hexdigest()

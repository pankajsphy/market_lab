"""Read saved distribution-forecast reports without running models.

Only the generated US forecast/comparison HTML files are exposed -- never the
datasets or the model store. Reports are written by
`market_lab.forecasting.distribution` (its CLI or the scheduled task) into the
report directory named in config/forecasting.toml.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import tomllib
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse

router = APIRouter(prefix="/api/forecasts", tags=["forecasts"])
logger = logging.getLogger(__name__)

_KINDS = {
    "model_comparison": ("comparison", "Model comparison"),
    "forecast": ("ensemble", "Ensemble"),
    "markov_forecast": ("markov", "Volatility Markov"),
    "dtmc_forecast": ("dtmc", "DTMC"),
    "dtmc2_forecast": ("dtmc2", "Second-order DTMC"),
    "hmm_forecast": ("hmm", "HMM"),
    "analog_forecast": ("analog", "Historical analog"),
    "historical_forecast": ("historical", "Historical baseline"),
}
_REPORT_NAME = re.compile(
    r"(?P<symbol>US\.[A-Z0-9][A-Z0-9.-]*)_(?P<kind>" + "|".join(_KINDS) + r")\.html"
)
_NO_CACHE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _directory() -> Path:
    override = os.environ.get("MARKET_LAB_FORECAST_REPORT_DIR")
    if override:
        return Path(override).expanduser().resolve()
    from market_lab.forecasting.distribution.config import DEFAULT_CONFIG

    try:
        with DEFAULT_CONFIG.open("rb") as stream:
            directory = tomllib.load(stream).get("report", {}).get("directory", "../outputs/forecasting")
    except FileNotFoundError:
        directory = "../outputs/forecasting"
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(503, "The forecast report location could not be read.") from exc
    return (DEFAULT_CONFIG.parent / directory).resolve()


def _contained_file(root: Path, name: str) -> Path | None:
    path = (root / name).resolve()
    # A report-looking symlink must not expose files outside the report folder.
    return path if path.parent == root and path.is_file() else None


@router.get("")
def catalog() -> JSONResponse:
    root = _directory()
    symbols: dict[str, list[dict]] = {}
    unavailable = 0
    try:
        for path in sorted(root.glob("*.html")):
            match = _REPORT_NAME.fullmatch(path.name)
            if not match or _contained_file(root, path.name) is None:
                continue
            sidecar = _contained_file(root, path.with_suffix(".json").name)
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar else None
                if not isinstance(data, dict) or data.get("symbol") != match["symbol"]:
                    raise ValueError("missing or mismatched report metadata")
                if not isinstance(data.get("as_of_session"), str) or not isinstance(data.get("generated_at"), str):
                    raise ValueError("missing report dates")
            except (OSError, ValueError) as exc:
                unavailable += 1
                logger.warning("Forecast report metadata unavailable for %s: %s", path.name, exc)
                continue
            report_id, label = _KINDS[match["kind"]]
            symbols.setdefault(match["symbol"], []).append({
                "id": report_id, "label": label, "filename": path.name,
                "url": f"/api/forecasts/reports/{path.name}",
                "as_of_session": data["as_of_session"], "generated_at": data["generated_at"],
            })
    except OSError as exc:
        logger.warning("Forecast report directory unavailable: %s", exc)
        raise HTTPException(503, "Saved forecast reports are temporarily unavailable.") from exc
    order = [value[0] for value in _KINDS.values()]
    detail = f"{unavailable} saved report(s) have incomplete metadata and are unavailable." if unavailable else None
    if not symbols and not detail:
        detail = "No saved forecasts yet. Reports will appear here after they are generated."
    return JSONResponse({"symbols": [{"symbol": symbol, "reports": sorted(reports, key=lambda r: order.index(r["id"]))}
                                     for symbol, reports in sorted(symbols.items())], "detail": detail}, headers=_NO_CACHE)


@router.get("/reports/{filename}")
def report(filename: str, embedded: bool = False, theme: Literal["light", "dark"] = "light") -> HTMLResponse:
    if not _REPORT_NAME.fullmatch(filename):
        raise HTTPException(404, "Saved report not found.")
    path = _contained_file(_directory(), filename)
    if path is None:
        raise HTTPException(404, "Saved report not found. Refresh the report list.")
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise HTTPException(503, "This saved report could not be read. Try refreshing.") from exc
    if embedded:
        # Also included in the document because the UI renders a fetched
        # document in srcDoc. The iframe supplies the separate sandbox.
        policy = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">'
        content = content.replace('<html lang="en">', '<html lang="en">' + policy, 1)
        style = _EMBED_STYLE.replace("__PALETTE__", _DARK if theme == "dark" else _LIGHT)
        content = content.replace("</html>", style + _RESIZE_BRIDGE + "</html>")
    return HTMLResponse(content, headers={**_NO_CACHE,
        "Content-Security-Policy": "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
    })


# The page around the report uses market_lab_sim's palette (frontend/src/styles/sim.css), so the report matches it.
_LIGHT = "color-scheme:light;--bg:#f5f7f9;--surface:#fff;--ink:#172b40;--muted:#657589;--line:#dfe6ec;--primary:#087f75;--up:#087f75;--warn-bg:#fff8e9;--warn-ink:#826326"
_DARK = "color-scheme:dark;--bg:#151d20;--surface:#182125;--ink:#e4eef1;--muted:#8fa1ad;--line:#26323a;--primary:#3fb3a5;--up:#3fb3a5;--warn-bg:#2e2616;--warn-ink:#e5c47a"
_EMBED_STYLE = """<style>
:root{__PALETTE__;background:var(--bg);color:var(--ink)}
main{max-width:none;padding:0 0 20px}#related-models,nav#links{display:none}
.panel,.card{background:var(--surface);border-color:var(--line)}
select{background:var(--surface);color:var(--ink);border-color:var(--line)}
td,th{border-color:var(--line)}.muted,small,th,.notes,footer{color:var(--muted)}
a,.eyebrow{color:var(--primary)}.positive{color:var(--up)}
.notice,.badge,.demo{background:var(--warn-bg);color:var(--warn-ink);border-color:var(--line)}
svg text{fill:var(--muted)}
@media(max-width:600px){header{display:block}.grid{grid-template-columns:1fr}.split{grid-template-columns:1fr}main{padding:0 0 16px}}
</style>"""
_RESIZE_BRIDGE = """<script>
(() => {
  const main = document.querySelector('main');
  if (!main) return;
  let last = 0;
  const resize = () => {
    const height = Math.ceil(main.getBoundingClientRect().height) + 24;
    if (height !== last) {
      last = height;
      parent.postMessage({type:'market-lab-forecast-height', height}, '*');
    }
  };
  new ResizeObserver(resize).observe(main);
  resize();
})();
</script>"""

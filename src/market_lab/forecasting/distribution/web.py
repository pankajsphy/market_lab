"""Local research UI and JSON endpoints backed by the options replay engines."""
from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from threading import Lock
from urllib.parse import quote, unquote, urlsplit, parse_qs
import hashlib
import json
import re
import secrets
import uuid

import pandas as pd

from .config import symbol
from .data.storage import json_safe, save_csv, save_json
from .strangle import StrangleRules, compare_targets
from .strangle_cli import synthetic_strangles
from .spreads import SpreadRules, SpreadStructure, compare_targets as compare_spreads
from .spreads_cli import synthetic_spreads
from .data.opend_ui import OpenDData, Recordings


ASSETS = Path(__file__).with_name("ui")
MAX_BODY = 25 * 1024 * 1024
RUN_ID = re.compile(r"[a-f0-9]{32}")


def spread_structure(payload):
    strategy = payload.get("strategy", "strangle")
    if strategy not in ("strangle", "ratio_spread", "backspread"):
        raise ValueError("Choose strangle, ratio_spread or backspread.")
    settings = payload.get("structure", {})
    if not isinstance(settings, dict) or set(settings) - (set(SpreadStructure.__dataclass_fields__) - {"strategy"}):
        raise ValueError("Unrecognized spread structure settings.")
    if strategy == "strangle":
        if settings:
            raise ValueError("Spread structure settings do not apply to a strangle.")
        return None
    for key in ("long_count", "short_count"):
        if key in settings and type(settings[key]) is not int:
            raise ValueError(f"{key} must be a positive integer.")
    if "capital_basis" in settings and type(settings["capital_basis"]) not in (int, float):
        raise ValueError("Reference capital must be a positive number.")
    return SpreadStructure(strategy=strategy, **settings)


def run_comparison(payload, *, recordings=None):
    """Validate a browser request; never accept a local path from the browser."""
    if not isinstance(payload, dict) or payload.get("mode") not in {"demo", "upload", "opend"}:
        raise ValueError("Choose the synthetic demo, an OpenD recording or historical CSV files.")
    targets = payload.get("targets", [.10, .15])
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 10
            or any(type(t) not in (int, float) for t in targets)):
        raise ValueError("Supply between one and ten numeric profit targets.")
    structure = spread_structure(payload)
    rule_type = SpreadRules if structure else StrangleRules
    settings = payload.get("rules", {})
    allowed = set(rule_type.__dataclass_fields__) - {"take_profit"}
    if not isinstance(settings, dict) or set(settings) - allowed:
        raise ValueError("Unrecognized strategy settings.")
    for name, value in settings.items():
        if value is None and name not in {"stop_loss", "remaining_max_minutes"}:
            raise ValueError(f"Enter a value for {name}.")
        if name != "remaining_leg" and value is not None and type(value) not in (int, float):
            raise ValueError(f"{name} must be a number.")
    rules = rule_type(**settings)
    codes = payload.get("symbols", [])
    if not isinstance(codes, list) or any(not isinstance(c, str) for c in codes):
        raise ValueError("Stock symbols must be a list of US tickers.")
    cutoff = payload.get("validation_date") or None
    if cutoff is not None:
        if not isinstance(cutoff, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cutoff):
            raise ValueError("Validation date must use YYYY-MM-DD.")
        cutoff = pd.Timestamp(cutoff).tz_localize("America/New_York").tz_convert("UTC")
    input_files = None
    recording = None
    if payload["mode"] == "demo":
        if codes:
            raise ValueError("The synthetic demo uses DEMO; upload quotes to test real stocks.")
        quotes, trades, sessions = synthetic_spreads(structure) if structure else synthetic_strangles()
        source = "synthetic_mechanics_only"
    elif payload["mode"] == "opend":
        if recordings is None:
            raise ValueError("OpenD recordings are unavailable on this server.")
        recording, frames, input_files = recordings.frames(payload.get("recording_id"))
        expected = recording["structure"]
        actual = ({k: getattr(structure, k) for k in expected} if structure else {})
        if payload.get("strategy", "strangle") != recording["strategy"] or actual != expected:
            raise ValueError("Restore the recording's strategy and contract ratio before comparing it.")
        quotes, trades, sessions = frames
        source = "moomoo_opend_recording"
    else:
        inputs = payload.get("inputs", {})
        if not isinstance(inputs, dict) or not all(isinstance(inputs.get(k), str) and inputs[k].strip()
                                                  for k in ("quotes", "trades", "sessions")):
            raise ValueError("Upload all three CSVs: option quotes, trade entries and exchange sessions.")
        quotes, trades, sessions = (pd.read_csv(StringIO(inputs[k])) for k in ("quotes", "trades", "sessions"))
        input_files = {k: {"sha256": hashlib.sha256(inputs[k].encode("utf-8")).hexdigest()}
                       for k in ("quotes", "trades", "sessions")}
        source = "user_supplied_contract_quotes"
        if "symbol" not in trades or not trades.symbol.map(lambda v: isinstance(v, str)).all():
            raise ValueError("Trade entries need a symbol column with US ticker strings.")
        if codes:
            trades = trades[trades.symbol.map(symbol).isin({symbol(c) for c in codes})]
            if trades.empty:
                raise ValueError("No trade entries match those stocks. Leave the stock filter blank to use all entries.")
    engine = compare_spreads if structure else compare_targets
    summary, ledger = engine(quotes, trades, sessions, targets=targets, rules=rules, validation_start=cutoff,
                             **({"structure": structure} if structure else {}))
    summary.update(source=source, input_files=input_files, input_symbols=sorted(ledger.symbol.unique()),
                   implementation_sha256=hashlib.sha256(b"".join(Path(__file__).with_name(f).read_bytes()
                       for f in (("spreads.py", "strangle.py") if structure else ("strangle.py",)))).hexdigest())
    if recording:
        summary["recording_id"] = recording["id"]
        summary["recording_status"] = recording["status"]
        summary["notes"].append("OpenD snapshots were recorded locally at approximately ten-second intervals; snapshot update_time is the freshness proxy. This is sampled forward data, not historical NBBO or a forecast. Moves between samples can be missed.")
    return summary, ledger


class ResearchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, directory, port=8767, *, opend=None, recordings=None):
        self.report_root = Path(directory).resolve()
        self.report_root.mkdir(parents=True, exist_ok=True)
        self.csrf_token = secrets.token_urlsafe(32)
        self.run_lock = Lock()
        self.opend = opend or OpenDData({"host": "127.0.0.1", "port": 11111})
        self.recordings = recordings or Recordings(self.report_root / "opend" / "recordings", self.opend)
        super().__init__(("127.0.0.1", port), ResearchHandler)


    def server_close(self):
        self.recordings.close()
        super().server_close()


class ResearchHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(args[2].report_root), **kwargs)

    def _host_ok(self):
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def _send(self, content, content_type="application/json; charset=utf-8", status=200, *, attachment=None):
        if isinstance(content, str):
            content = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _json(self, value, status=200):
        self._send(json.dumps(json_safe(value), allow_nan=False), status=status)

    def _run_dir(self, run_id):
        if not RUN_ID.fullmatch(run_id):
            raise ValueError("Invalid saved-run identifier.")
        folder = (self.server.report_root / "strangle" / "ui_runs" / run_id).resolve()
        if not folder.is_relative_to(self.server.report_root):
            raise ValueError("Invalid saved-run directory.")
        return folder

    def _links(self, run_id):
        prefix = f"/api/strangle/runs/{run_id}"
        return {"summary": prefix + "/summary.json", "trades": prefix + "/trades.csv"}

    def _reports_page(self):
        links = []
        for path in sorted(self.server.report_root.rglob("*.html")):
            relative = path.relative_to(self.server.report_root)
            if path.resolve().is_relative_to(self.server.report_root) and not any(p.startswith(".") for p in relative.parts):
                links.append(f'<a class="report-link" href="/{quote(relative.as_posix())}">{escape(relative.as_posix())}<span>Open report →</span></a>')
        return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Saved forecasts · Market Lab</title><link rel="stylesheet" href="/assets/strangle.css">'
                '<body><header class="topbar"><a class="brand" href="/strangle"><span class="brand-mark">M</span>Market Lab</a>'
                '<nav><a href="/strangle">Options strategies</a><a class="active" href="/reports/">Saved forecasts</a></nav></header>'
                '<main class="reports-page"><p class="eyebrow">RESEARCH LIBRARY</p><h1>Saved forecasts</h1>'
                '<p class="muted">Your existing stock forecasts and model comparisons.</p><div class="report-list">'
                + ("".join(links) or '<p>No saved reports yet. Existing forecast commands will add them here.</p>') + '</div></main></body></html>')

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._json({"error": "Unrecognized local host."}, 403)
        path = urlsplit(self.path).path
        if path in {"/", "/strangle", "/strangle/", "/options", "/options/"}:
            html = (ASSETS / "strangle.html").read_text().replace("__CSRF_TOKEN__", self.server.csrf_token)
            return self._send(html, "text/html; charset=utf-8")
        if path in {"/reports", "/reports/"}:
            return self._send(self._reports_page(), "text/html; charset=utf-8")
        if path in {"/assets/strangle.css", "/assets/strangle.js", "/assets/opend.js"}:
            kind = "text/css" if path.endswith(".css") else "text/javascript"
            return self._send((ASSETS / Path(path).name).read_bytes(), kind + "; charset=utf-8")
        if path.startswith("/api/opend/"):
            try:
                query = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
                if path == "/api/opend/stocks":
                    return self._json(self.server.opend.stocks(query.get("query", "")))
                if path == "/api/opend/expiries":
                    return self._json(self.server.opend.expiries(query.get("symbol", "")))
                if path == "/api/opend/chain":
                    return self._json(self.server.opend.chain(query.get("symbol", ""), query.get("expiry")))
                if path == "/api/opend/recordings":
                    return self._json(self.server.recordings.history())
                match = re.fullmatch(r"/api/opend/recordings/([a-f0-9]{32})(?:/(quotes|entries|sessions)\.csv)?", path)
                if match:
                    if match[2]:
                        file = self.server.recordings._folder(match[1]) / (match[2] + ".csv")
                        return self._send(file.read_bytes(), "text/csv; charset=utf-8", attachment="opend_" + match[2] + ".csv")
                    return self._json(self.server.recordings.get(match[1]))
                return self._json({"error": "Unknown OpenD data endpoint."}, 404)
            except RuntimeError as exc:
                return self._json({"error": str(exc)}, 503)
            except (ValueError, TypeError, KeyError) as exc:
                return self._json({"error": str(exc)}, 400)
            except OSError:
                return self._json({"error": "That recording is unavailable."}, 404)
        if path.startswith("/api/strangle/examples/"):
            name = path.rsplit("/", 1)[-1]
            names = ["quotes.csv", "entries.csv", "sessions.csv"]
            if name not in names:
                return self._json({"error": "Unknown example file."}, 404)
            try:
                query = {k: v[-1] for k, v in parse_qs(urlsplit(self.path).query).items()}
                settings = {k: query[k] for k in ("option_type", "long_count", "short_count", "capital_basis") if k in query}
                for key in ("long_count", "short_count"):
                    if key in settings:
                        settings[key] = int(settings[key])
                if "capital_basis" in settings:
                    settings["capital_basis"] = float(settings["capital_basis"])
                structure = spread_structure({"strategy": query.get("strategy", "strangle"), "structure": settings})
                frames = synthetic_spreads(structure) if structure else synthetic_strangles()
                frame = frames[names.index(name)]
            except (ValueError, TypeError):
                return self._json({"error": "Choose a valid strategy and contract ratio before downloading samples."}, 400)
            return self._send(frame.to_csv(index=False), "text/csv; charset=utf-8", attachment="synthetic_" + name)
        if path == "/api/strangle/runs":
            runs = []
            parent = self.server.report_root / "strangle" / "ui_runs"
            for folder in sorted(parent.glob("*"), key=lambda p: p.name):
                if RUN_ID.fullmatch(folder.name) and folder.resolve().is_relative_to(self.server.report_root):
                    try:
                        summary = json.loads((folder / "summary.json").read_text())
                        runs.append({key: summary.get(key) for key in ("run_id", "created_at", "source", "input_symbols", "input_trades", "targets", "strategy", "structure")})
                    except (OSError, ValueError):
                        continue
            return self._json(sorted(runs, key=lambda r: r["created_at"] or "", reverse=True)[:50])
        match = re.fullmatch(r"/api/strangle/runs/([a-f0-9]{32})(?:/(summary.json|trades.csv))?", path)
        if match:
            try:
                folder = self._run_dir(match[1])
                for name in ("summary.json", "ledger.json", "trades.csv"):
                    if not (folder / name).resolve().is_relative_to(folder):
                        raise ValueError("Invalid saved-run file.")
                if match[2]:
                    kind = "text/csv" if match[2].endswith("csv") else "application/json"
                    return self._send((folder / match[2]).read_bytes(), kind + "; charset=utf-8", attachment=match[2])
                return self._json({"summary": json.loads((folder / "summary.json").read_text()),
                                   "ledger": json.loads((folder / "ledger.json").read_text()), "downloads": self._links(match[1])})
            except (OSError, ValueError):
                return self._json({"error": "This saved run is unavailable."}, 404)
        if path.startswith(("/api/", "/assets/")):
            return self._json({"error": "Not found."}, 404)
        # Preserve the original report URLs while containing static reads to the
        # report directory, including symlink targets. Do not expose directories.
        relative = Path(unquote(path).lstrip("/"))
        file = (self.server.report_root / relative).resolve()
        if (not file.is_relative_to(self.server.report_root) or any(p.startswith(".") for p in relative.parts)
                or not file.is_file()):
            return self._json({"error": "Report not found."}, 404)
        if file.suffix.lower() == ".html":
            html = file.read_text()
            nav = ('<nav data-market-lab-nav style="padding:14px 24px;background:#fff;border-bottom:1px solid #dce4ea;font:14px system-ui">'
                   '<a href="/strangle" style="color:#0b7770;margin-right:24px">← Options strategies</a>'
                   '<a href="/reports/" style="color:#0b7770">Saved forecasts</a></nav>')
            if "data-market-lab-nav" not in html:
                html = re.sub(r"(?i)(<main\b|<body\b[^>]*>)", lambda m: m[0] + nav if m[0].lower().startswith("<body") else nav + m[0], html, count=1)
            return self._send(html, "text/html; charset=utf-8")
        return self._send(file.read_bytes(), self.guess_type(str(file)))

    def do_POST(self):
        origin = self.headers.get("Origin")
        if (not self._host_ok() or (origin is not None and origin != "http://" + self.headers.get("Host", ""))
                or not secrets.compare_digest(self.headers.get("X-Market-Lab-Token", ""), self.server.csrf_token)):
            return self._json({"error": "Reload this local page before running a comparison."}, 403)
        path = urlsplit(self.path).path
        opend_path = path in {"/api/opend/preview", "/api/opend/recordings/start", "/api/opend/recordings/stop"}
        if path != "/api/strangle/run" and not opend_path:
            return self._json({"error": "Not found."}, 404)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BODY:
            return self._json({"error": "Upload three CSVs with a combined request size below 25 MB."}, 413)
        if self.headers.get_content_type() != "application/json":
            return self._json({"error": "Expected JSON input."}, 415)
        if not self.server.run_lock.acquire(blocking=False):
            return self._json({"error": "A comparison is already running. Please try again when it finishes."}, 409)
        try:
            def invalid_constant(value):
                raise ValueError(f"Invalid numeric value: {value}")
            payload = json.loads(self.rfile.read(length), parse_constant=invalid_constant)
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            if opend_path:
                if path == "/api/opend/preview":
                    return self._json(self.server.opend.preview(payload))
                if path.endswith("/start"):
                    return self._json(self.server.recordings.start(payload))
                return self._json(self.server.recordings.stop(payload.get("recording_id")))
            summary, ledger = run_comparison(payload, recordings=self.server.recordings)
            run_id = uuid.uuid4().hex
            summary.update(run_id=run_id, created_at=datetime.now(timezone.utc).isoformat())
            folder = self._run_dir(run_id)
            save_csv(folder / "trades.csv", ledger)
            save_json(folder / "ledger.json", ledger.to_dict("records"))
            save_json(folder / "summary.json", summary)  # Publish last: only complete runs appear in history.
            self._json({"summary": summary, "ledger": ledger.to_dict("records"), "downloads": self._links(run_id)})
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            self._json({"error": str(exc)}, 400)
        except RuntimeError as exc:
            self._json({"error": str(exc)}, 503)
        except OSError:
            self._json({"error": "The result could not be saved. Check the report folder permissions."}, 500)
        finally:
            self.server.run_lock.release()


def serve(directory, port=8767, *, opend_config=None):
    gateway = OpenDData(opend_config or {"host": "127.0.0.1", "port": 11111})
    with ResearchServer(directory, port, opend=gateway) as server:
        print(f"Market Lab UI: http://127.0.0.1:{server.server_port}/strangle", flush=True)
        print(f"Saved forecasts: http://127.0.0.1:{server.server_port}/reports/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

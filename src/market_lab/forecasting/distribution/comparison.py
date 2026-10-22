"""Compare completed experiments on common dates without selecting a model."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import hashlib
import json

import numpy as np
import pandas as pd

from .calibration import disjoint_count, feature_key
from .data.storage import load_dataset, save_json, json_safe
from .provenance import experiment_signature


METRICS = ["brier_up", "log_loss_up", "crps", "coverage_0.8", "width_0.8", "coverage_0.95", "absolute_error"]


def stem(code, model):
    return code if model == "ensemble" else f"{code}_{model}"


def summary(group, model, variant):
    return {"model": model, "variant": variant, "origins": len(group),
            "first_origin": str(group.origin.min()), "last_origin": str(group.origin.max()),
            "disjoint_windows": disjoint_count(group.to_dict("records")),
            "metrics": {c: float(group[c].mean()) for c in METRICS if c in group}}


def difference(left, right, horizon, step, seed):
    """Approximate paired block intervals; no independent-observation claim."""
    left, right = left.sort_values("origin"), right.sort_values("origin")
    if list(left.origin) != list(right.origin):
        raise ValueError("Comparison requires identical forecast origins.")
    n, block = len(left), max(5, int(np.ceil(horizon/step)))
    indices = None
    if n >= 30 and n//block >= 5:
        rng = np.random.default_rng(seed+horizon)
        starts = rng.integers(0, n-block+1, size=(1000, int(np.ceil(n/block))))
        indices = (starts[:, :, None]+np.arange(block)).reshape(1000, -1)[:, :n]
    metrics = {}
    for name in ("brier_up", "crps"):
        delta = left[name].to_numpy()-right[name].to_numpy()
        metrics[name] = {"mean": float(delta.mean()), "interval_95": None if indices is None else
                         np.quantile(delta[indices].mean(axis=1), [.025, .975]).tolist()}
    return {"origins": n, "block_origins": block, "metrics": metrics}


def compare(cfg, code, models):
    models = list(dict.fromkeys(models))
    if len(models) < 2 or "historical" in models:
        raise ValueError("Compare at least two fitted models; the historical baseline is added automatically.")
    out = cfg["report"]["directory"]
    bars, options, surface, _ = load_dataset(cfg["data"]["directory"], code)
    frames, forecasts, experiments = {}, {}, {}
    for model in models:
        prefix = stem(code, model)
        required = [out/f"{prefix}_{suffix}" for suffix in ("backtest.json", "backtest.csv", "forecast.json")]
        if not all(p.exists() for p in required):
            raise ValueError(f"Run backtest --symbols {code} --model {model} before comparing.")
        experiment = json.loads(required[0].read_text())
        forecast = json.loads(required[2].read_text())
        model_cfg = deepcopy(cfg)
        model_cfg["forecast"]["model"] = model
        signature = experiment_signature(bars, options, surface, model_cfg)
        if (experiment.get("experiment_signature") != signature or forecast.get("experiment_signature") != signature
                or experiment.get("rows_sha256") != hashlib.sha256(required[1].read_bytes()).hexdigest()):
            raise ValueError(f"{model} has stale or mismatched results; rerun its backtest.")
        frames[model] = pd.read_csv(required[1], keep_default_na=False)
        forecasts[model] = {int(row["horizon_sessions"]): row for row in forecast["forecasts"]}
        experiments[model] = {"signature": signature, "skipped_origins": len(experiment.get("skipped_origins", [])),
                              "evaluation_origins": int(frames[model][frames[model].model == model].origin.nunique())}
    horizons = sorted(set.intersection(*(set(f.horizon_sessions.astype(int)) for f in frames.values())))
    scopes = {}
    for scope in ("current", "all"):
        results = []
        for h in horizons:
            raw, calibrated = {}, {}
            for model in models:
                frame = frames[model]
                part = frame[(frame.model == model) & (frame.horizon_sessions == h)]
                if scope == "current":
                    current = feature_key(forecasts[model][h]["training"].get("active_features", []))
                    part = part[part.feature_key == current]
                raw[model] = part[part.variant == "raw"]
                calibrated[model] = part[part.variant == "calibrated"]
            common = set.intersection(*(set(f.origin) for f in raw.values()))
            item = {"horizon_sessions": h, "raw_scores": [], "calibration_scores": [],
                    "model_differences": [], "calibration_differences": [],
                    "available_raw_origins": {m: len(f) for m, f in raw.items()},
                    "common_origins": len(common), "common_calibrated_origins": 0}
            baseline = frames[models[0]]
            baseline = baseline[(baseline.model == "historical") & (baseline.variant == "raw") & (baseline.horizon_sessions == h)]
            if common:
                matched = {m: f[f.origin.isin(common)] for m, f in raw.items()}
                item["raw_scores"] = [summary(f, m, "raw") for m, f in matched.items()]
                item["raw_scores"].append(summary(baseline[baseline.origin.isin(common)], "historical", "raw"))
                for left, right in (("dtmc2", "dtmc"), ("hmm", "dtmc"), ("hmm", "ensemble")):
                    if left in matched and right in matched:
                        item["model_differences"].append({"left": left, "right": right,
                            **difference(matched[left], matched[right], h, cfg["backtest"]["step_sessions"], cfg["forecast"]["seed"])})
            common_calibrated = common.intersection(*(set(f.origin) for f in calibrated.values()))
            item["common_calibrated_origins"] = len(common_calibrated)
            if common_calibrated:
                for model in models:
                    original = raw[model][raw[model].origin.isin(common_calibrated)]
                    adjusted = calibrated[model][calibrated[model].origin.isin(common_calibrated)]
                    item["calibration_scores"].extend([summary(original, model, "raw"), summary(adjusted, model, "calibrated")])
                    item["calibration_differences"].append({"model": model,
                        **difference(adjusted, original, h, cfg["backtest"]["step_sessions"], cfg["forecast"]["seed"])})
                item["calibration_scores"].append(summary(baseline[baseline.origin.isin(common_calibrated)], "historical", "raw"))
            results.append(item)
        scopes[scope] = results
    report = {"symbol": code, "models": models, "as_of_session": str(bars.index[-1].date()),
              "generated_at": datetime.now(timezone.utc).isoformat(), "experiments": experiments,
              "scopes": scopes,
              "calibration_availability": {m: [{"horizon_sessions": h, "status": r["calibration"]["status"],
                      "samples": r["calibration"]["samples"], "disjoint_windows": r["calibration"]["disjoint_windows"]}
                      for h, r in forecasts[m].items()] for m in models},
              "notes": ["All models and the baseline in each table use identical dates within each horizon. Different horizons and the original/adjusted comparisons can cover different periods.",
                        "The matching-current-inputs view keeps forecasts with each model's current feature names. All-historical-inputs also includes earlier configurations without optional IV features.",
                        "Dates excluded because of missing inputs or failed fits are absent from the common sample. This restricts the scope of the comparison and can introduce selection bias.",
                        "Brier/log loss/CRPS measure forecast quality; lower is better. Interval coverage must be assessed alongside width. A better score alone does not establish calibration.",
                        "Score differences are paired. Approximate moving-block intervals retain local dependence but can be unreliable under nonstationarity or gaps; no multiple-comparison adjustment or significance claim is made.",
                        "These outcomes evaluate the current fixed configurations. No model, window, feature set or calibration setting is optimized or promoted using these results."]}
    save_json(out/f"{code}_model_comparison.json", report)
    payload = json.dumps(json_safe(report), allow_nan=False).replace("<", "\\u003c")
    path = out/f"{code}_model_comparison.html"
    path.write_text(TEMPLATE.replace("__TITLE__", escape(code)).replace("__PAYLOAD__", payload))
    return path


TEMPLATE = r'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>__TITLE__ · Model comparison</title>
<style>:root{font:15px system-ui;color:#243247;background:#f1f5f7}*{box-sizing:border-box}body{margin:0}main{max-width:1200px;margin:auto;padding:32px 22px}h1{font-size:30px;letter-spacing:-.7px}h2{font-size:19px;margin-top:0}.muted,small{color:#627084}p,li{line-height:1.6}.eyebrow{color:#08796e;font-size:12px;letter-spacing:2px;font-weight:700}.panel{background:white;border:1px solid #dce4ea;border-radius:12px;padding:22px;margin:22px 0}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:10px 8px;text-align:right;border-bottom:1px solid #edf1f3;font-size:13px}th{font-size:11px;text-transform:uppercase;color:#627084}th:first-child,td:first-child{text-align:left}select{font:inherit;padding:9px;margin:8px;border:1px solid #bdcdd9;border-radius:7px;background:white}nav a{margin-right:16px;color:#08796e}footer{font-size:12px;color:#627084}.notice{background:#fff0cc;color:#794b00;border-radius:8px;padding:13px}.controls{display:flex;flex-wrap:wrap;gap:20px}</style>
<main><div class="eyebrow">MARKET LAB / CHRONOLOGICAL EVALUATION</div><h1 id="heading"></h1><p id="sub" class="muted"></p><nav id="links"></nav><p class="notice">These comparisons assess fixed research models. They do not establish future predictive advantage or select a model automatically.</p><div class="controls"><label>Horizon<select id="horizon"></select>sessions</label><label>Forecast inputs<select id="scope"><option value="current">Matching current inputs</option><option value="all">All historical inputs</option></select></label></div>
<section class="panel"><h2>Original model estimates · same forecast dates</h2><p id="raw-note" class="muted"></p><div class="scroll"><table><thead><tr><th>Model</th><th>Forecasts</th><th>Brier · up</th><th>Log loss · up</th><th>CRPS</th><th>80% coverage</th><th>80% width</th><th>95% coverage</th></tr></thead><tbody id="raw"></tbody></table></div></section>
<section class="panel"><h2>Do the additional models improve the scores?</h2><p class="muted">Left model minus right model. Negative differences favor the left model. Intervals are approximate 95% block intervals; uncertainty can remain larger than shown.</p><div class="scroll"><table><thead><tr><th>Comparison</th><th>Brier difference</th><th>CRPS difference</th></tr></thead><tbody id="differences"></tbody></table></div></section>
<section class="panel"><h2>Calibration · common dates across all models</h2><p id="cal-note" class="muted"></p><div class="scroll"><table><thead><tr><th>Model / estimate</th><th>Forecasts</th><th>Brier · up</th><th>Log loss · up</th><th>CRPS</th><th>80% coverage</th><th>80% width</th><th>95% coverage</th></tr></thead><tbody id="calibrated"></tbody></table></div><p class="muted">Each model's individual report also shows its own larger calibration sample where available.</p></section>
<section class="panel"><h2>Calibration available for the latest forecast</h2><div class="scroll"><table><thead><tr><th>Model</th><th>Status</th><th>Completed forecasts</th><th>Disjoint windows</th></tr></thead><tbody id="availability"></tbody></table></div><p class="muted">Availability means the evidence threshold for fitting a correction was met. It does not establish that the correction improves predictions.</p></section>
<section class="panel"><h2>Scope and limitations</h2><div id="coverage" class="muted"></div><ul id="notes" class="muted"></ul></section><footer id="footer"></footer></main>
<script id="data" type="application/json">__PAYLOAD__</script><script>
const data=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id),pct=x=>x==null?'—':(x*100).toFixed(1)+'%',num=x=>x==null?'—':x.toFixed(4),esc=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const labels={ensemble:'Ensemble',markov:'Volatility Markov',dtmc:'DTMC',dtmc2:'Second-order DTMC',hmm:'HMM',historical:'Historical baseline'},label=m=>labels[m]||esc(m);
$('heading').textContent=data.symbol+' · Model comparison';$('sub').textContent='Data through '+data.as_of_session+' · Models compared on the same forecast dates';
$('links').innerHTML=data.models.map(m=>`<a href="${data.symbol}${m==='ensemble'?'':'_'+m}_forecast.html">${label(m)}</a>`).join('');
$('horizon').innerHTML=data.scopes.all.map(r=>`<option value="${r.horizon_sessions}">${r.horizon_sessions}</option>`).join('');
$('notes').innerHTML=data.notes.map(n=>'<li>'+esc(n)+'</li>').join('');$('footer').textContent='Generated '+data.generated_at;
$('coverage').innerHTML=Object.entries(data.experiments).map(([m,e])=>'<p>'+label(m)+': '+e.evaluation_origins+' evaluated forecast dates; '+e.skipped_origins+' unavailable or failed fitting dates.</p>').join('');
function rows(scores,variants){return scores.map(s=>`<tr><td>${label(s.model)}${variants?' · '+(s.variant==='calibrated'?'adjusted':'original'):''}</td><td>${s.origins}</td><td>${num(s.metrics.brier_up)}</td><td>${num(s.metrics.log_loss_up)}</td><td>${num(s.metrics.crps)}</td><td>${pct(s.metrics['coverage_0.8'])}</td><td>${pct(s.metrics['width_0.8'])}</td><td>${pct(s.metrics['coverage_0.95'])}</td></tr>`).join('');}
function delta(v){return num(v.mean)+'<br><small>'+(v.interval_95?v.interval_95.map(num).join(' to '):'Insufficient blocks for interval')+'</small>';}
function render(){const h=+$('horizon').value,r=data.scopes[$('scope').value].find(r=>r.horizon_sessions===h),s=r.raw_scores[0],c=r.calibration_scores[0];
 $('raw-note').textContent=s?`${s.origins} common forecast dates · ${s.first_origin} to ${s.last_origin} · ${s.disjoint_windows} disjoint outcome windows (not necessarily independent)`:'No common forecast dates.';
 $('raw').innerHTML=rows(r.raw_scores,false);$('differences').innerHTML=r.model_differences.map(d=>`<tr><td>${label(d.left)} − ${label(d.right)}</td><td>${delta(d.metrics.brier_up)}</td><td>${delta(d.metrics.crps)}</td></tr>`).join('');
 $('cal-note').textContent=c?`${c.origins} common dates with eligible adjustments · ${c.first_origin} to ${c.last_origin} · ${c.disjoint_windows} disjoint outcome windows`:'No dates have eligible calibration for every model at this horizon. See the individual reports for available evidence.';
 $('calibrated').innerHTML=rows(r.calibration_scores,true);$('availability').innerHTML=data.models.map(m=>{const a=data.calibration_availability[m].find(a=>a.horizon_sessions===h);return `<tr><td>${label(m)}</td><td>${a.status==='applied'?'Correction available':'More evidence needed'}</td><td>${a.samples}</td><td>${a.disjoint_windows}</td></tr>`;}).join('');}
$('horizon').onchange=render;$('scope').onchange=render;render();
</script></html>'''

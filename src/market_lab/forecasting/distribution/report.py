from pathlib import Path
from html import escape
import json

from .data.storage import json_safe


def write_report(report, path: Path):
    payload = json.dumps(json_safe(report), allow_nan=False).replace("<", "\\u003c")
    title = escape(report["symbol"])
    html = TEMPLATE.replace("__TITLE__", title).replace("__PAYLOAD__", payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html)
    return path


TEMPLATE = r'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Market Lab Sim</title>
<style>
:root{font:15px system-ui,sans-serif;color:#243247;background:#f1f5f7}*{box-sizing:border-box}
body{margin:0}main{max-width:1180px;margin:auto;padding:36px 24px}header{display:flex;justify-content:space-between;gap:20px;align-items:center}
h1{font-size:32px;letter-spacing:-1px;margin:8px 0}h2{font-size:18px;margin:0 0 18px}p{line-height:1.6}
.eyebrow{font-size:12px;font-weight:700;letter-spacing:2px;color:#0b7770}.muted,small{color:#627084}
.badge{background:#fff0cc;color:#794b00;border:1px solid #efd99d;border-radius:7px;padding:8px 12px;display:inline-block}
.demo{background:#fff0cc;border-left:4px solid #c17f00;padding:14px;margin:22px 0}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:24px 0}.card,.panel{background:white;border:1px solid #dce4ea;border-radius:12px;padding:22px}
.value{font-size:27px;font-weight:650;margin-top:8px;letter-spacing:-.5px}.positive{color:#08796e}
.panel{margin-bottom:20px}.split{display:grid;grid-template-columns:1fr 1fr;gap:20px}
select{font:inherit;padding:10px 16px;border:1px solid #bdcdd9;border-radius:8px;background:white;margin-left:10px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{padding:11px 8px;text-align:right;border-bottom:1px solid #edf1f3;font-size:13px}th{font-size:11px;color:#627084;letter-spacing:.4px;text-transform:uppercase}td:first-child,th:first-child{text-align:left}
.scroll{overflow:auto}.notes{font-size:13px;color:#627084}.notes li{margin-bottom:8px;line-height:1.55}svg{width:100%;height:auto}footer{font-size:12px;padding:8px;color:#627084}
@media(max-width:800px){.grid{grid-template-columns:1fr 1fr}.split{grid-template-columns:1fr}header{display:block}.value{font-size:23px}main{padding:22px 14px}}
</style>
<main>
<header><div><div class="eyebrow">MARKET LAB / PROBABILITY RESEARCH</div><h1 id="heading"></h1><div class="muted" id="sub"></div></div><span class="badge" id="status">Research estimates</span></header>
<div id="demo"></div>
<nav id="related-models" class="notes" style="margin-top:18px"></nav>
<div style="margin-top:26px;display:flex;gap:16px;flex-wrap:wrap;align-items:center"><div><label for="horizon">Forecast horizon</label><select id="horizon"></select><span class="muted"> sessions</span></div><div><label for="estimate">Estimates</label><select id="estimate"><option value="raw">Original</option><option value="calibrated">Adjusted where supported</option></select></div></div>
<div class="grid"><div class="card"><small>Probability of finishing higher</small><div class="value positive" id="up"></div></div><div class="card"><small>Expected return</small><div class="value" id="mean"></div></div><div class="card"><small>Central 80% price range</small><div class="value" id="range"></div></div><div class="card"><small>95% value at risk · loss</small><div class="value" id="var"></div></div></div>
<section class="panel"><h2>Calibration evidence</h2><p id="calibration-note" class="muted"></p><div class="scroll"><table><thead><tr><th>Estimate</th><th>Original</th><th>Adjusted</th></tr></thead><tbody id="comparison"></tbody></table></div><p class="notes">A correction being applied does not establish reliability or predictive advantage. Evidence below comes from later outcomes that were unavailable when each historical correction was fitted.</p></section>
<section class="panel"><h2>Forecast price ranges</h2><div class="muted">Central 80% and 95% intervals across configured horizons. Dashed line: starting close.</div><div id="fan"></div></section>
<section class="panel" id="validation" hidden><h2>Walk-forward comparison</h2><div style="margin-bottom:18px"><label for="evaluation-scope">Forecast inputs</label><select id="evaluation-scope"><option value="current">Matching current inputs</option><option value="all">All historical inputs</option></select></div><div id="validation-note" class="muted"></div><div class="scroll"><table><thead><tr><th>Estimate</th><th>Forecasts</th><th>Brier · up</th><th>CRPS</th><th>80% coverage</th><th>80% width</th><th>95% coverage</th></tr></thead><tbody id="scores"></tbody></table></div><p class="notes" id="score-note"></p><div class="split"><div><h2>Probability reliability</h2><div id="reliability"></div><p class="notes">Horizontal: forecast probability of finishing higher. Vertical: observed frequency. The diagonal indicates agreement. Gray: original; green: adjusted. Numbers show observations per bin; outcomes may overlap.</p></div><div><h2>Change after adjustment</h2><div id="deltas" class="notes"></div><p class="notes">Negative score differences favor adjustment. Approximate 95% intervals use blocks of neighboring forecasts to retain local dependence. They do not establish significance under changing market conditions.</p></div></div></section>
<section class="panel"><h2>Evidence across horizons</h2><div class="scroll"><table><thead><tr><th>Sessions</th><th>Current status</th><th>Completed forecasts</th><th>Disjoint windows</th><th>Original P(up)</th><th>Adjusted P(up)</th></tr></thead><tbody id="horizon-evidence"></tbody></table></div><p class="notes">Calibration history uses the current model and, by default, the same available features. Disjoint windows are an evidence proxy; they can still be dependent. Different horizons do not share a guaranteed joint distribution.</p></section>
<section class="panel" id="state-panel" hidden><h2>Regime transitions</h2><p id="state-description" class="muted"></p><div id="state-probabilities" class="notes"></div><div class="scroll"><table id="transition-matrix"></table></div><p class="notes">Rows are the current state; columns are the next session's state. These are state transition probabilities, not probabilities that the stock will rise. Price forecasts also use the return distribution associated with each state.</p><div id="state-rules" class="notes"></div></section>
<div class="split"><section class="panel"><h2>Return distribution</h2><div id="cdf"></div><small>Cumulative probability of finishing at or below a return. The curve is sampled from the empirical distribution.</small></section>
<section class="panel"><h2>Selected horizon</h2><table id="detail"></table></section></div>
<section class="panel"><h2>Threshold probabilities</h2><div class="scroll"><table><thead><tr><th>Return threshold</th><th>Price</th><th>Finish ≤</th><th>Finish &gt;</th><th>Touch ≥</th><th>Touch ≤</th></tr></thead><tbody id="thresholds"></tbody></table></div><p class="muted">Finish refers to the closing price at the horizon. Touch uses the starting price and daily highs/lows within it.</p></section>
<div class="split"><section class="panel"><h2>Price and return quantiles</h2><table><thead><tr><th>Quantile</th><th>Return</th><th>Price</th></tr></thead><tbody id="quantiles"></tbody></table></section>
<section class="panel"><h2>Model evidence</h2><div id="evidence" class="notes"></div></section></div>
<section class="panel"><h2>Interpretation</h2><ul id="notes" class="notes"></ul></section>
<footer id="footer"></footer></main>
<script id="data" type="application/json">__PAYLOAD__</script>
<script>
const data=JSON.parse(document.getElementById('data').textContent), $=id=>document.getElementById(id);
const pct=n=>n==null?'—':(n*100).toFixed(1)+'%', money=n=>n==null?'—':'$'+n.toFixed(2);
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
$('heading').textContent=data.symbol+' · '+money(data.spot);
$('sub').textContent='As of '+data.as_of_session+' · '+data.model+' · '+data.history_rows.toLocaleString()+' daily observations';
$('related-models').innerHTML=(data.related_reports||[]).length?'Other saved models: '+data.related_reports.map(r=>`<a href="${esc(r.file)}">${esc(r.model.toUpperCase())}</a>`).join(' · '):'';
if(data.source==='synthetic')$('demo').innerHTML='<div class="demo"><strong>Synthetic demonstration.</strong> These figures exercise the software and are not forecasts for a real stock.</div>';
$('horizon').innerHTML=data.forecasts.map((f,i)=>`<option value="${i}">${f.horizon_sessions}</option>`).join('');
$('notes').innerHTML=data.notes.map(n=>'<li>'+esc(n)+'</li>').join('');
$('footer').textContent='Source: '+data.source+' · Generated '+data.generated_at+' · Return units: decimals in JSON, percentages here.';
if(data.regimes){
 const r=data.regimes, names=r.state_names||['calm','elevated','stressed'];
 const columns=r.model_type==='dtmc2'?r.base_state_names:names, matrix=r.model_type==='dtmc2'?r.conditional_next_state_matrix:r.transition_matrix;
 $('state-panel').hidden=false;
 $('state-description').textContent=(r.transition_estimator||'Volatility-regime Markov estimate')+' · Current state: '+r.state+(r.window_sessions?' · Last '+r.window_sessions+' sessions, from '+r.first_training_session:'')+(r.storage?' · '+(r.storage.cache_hit?'Saved fit reused':'New fit saved'):'')+(r.model_type==='hmm'?' · EM '+(r.converged?'converged':'did not converge'):'');
 $('state-probabilities').innerHTML=r.state_probabilities?'<p>Current regime probabilities: '+Object.entries(r.state_probabilities).map(([name,p])=>esc(name)+' '+pct(p)).join(' · ')+'</p>':'';
 $('transition-matrix').innerHTML='<thead><tr><th>'+(r.model_type==='dtmc2'?'Last two states / next state':'From / to')+'</th>'+columns.map(n=>'<th>'+esc(n)+'</th>').join('')+'</tr></thead><tbody>'+matrix.map((row,i)=>'<tr><td>'+esc(names[i])+'</td>'+row.map(p=>'<td>'+pct(p)+'</td>').join('')+'</tr>').join('')+'</tbody>';
 $('state-rules').innerHTML=(r.rules?'<ul>'+r.rules.map(v=>'<li>'+esc(v.state)+': '+esc(v.rule)+'</li>').join('')+'</ul>':'')+(r.unobserved_transition_rows?.length?'<p>Rows without observed transitions: '+esc(r.unobserved_transition_rows.join(', '))+'. '+esc(r.unobserved_row_policy)+'</p>':'')+(r.model_type==='hmm'?'<p>States are statistical clusters. Their names do not establish institutional accumulation, distribution, or other participant behavior.</p>':'');
}
const adjusted=f=>f.calibration?.status==='applied';
const shown=f=>$('estimate').value==='raw'?(f.raw||f):(f.calibrated||f);
$('horizon-evidence').innerHTML=data.forecasts.map(f=>`<tr><td>${f.horizon_sessions}</td><td>${adjusted(f)?'Correction available':f.calibration?.status==='disabled'?'Disabled':'More evidence needed'}</td><td>${f.calibration?.samples??0}</td><td>${f.calibration?.disjoint_windows??0}</td><td>${pct((f.raw||f).p_up)}</td><td>${pct(f.calibrated?.p_up)}</td></tr>`).join('');
function fan(){
 const fs=data.forecasts.map(shown), maxh=fs.at(-1).horizon_sessions;
 const interval=(f,p)=>f.intervals.find(v=>Math.abs(v.coverage-p)<1e-6);
 if(!fs.every(f=>interval(f,.95)&&interval(f,.8))){$('fan').textContent='Configure 80% and 95% intervals to show the fan chart.';return;}
 const lo=Math.min(data.spot,...fs.map(f=>interval(f,.95).lower_price)), hi=Math.max(data.spot,...fs.map(f=>interval(f,.95).upper_price)), span=hi-lo||1;
 const x=h=>64+h/maxh*916,y=v=>260-(v-lo)/span*218;
 let s='<svg viewBox="0 0 1020 315" role="img" aria-label="Price forecast intervals">';
 for(let i=0;i<5;i++){const v=lo+span*i/4;s+=`<line x1="64" y1="${y(v)}" x2="980" y2="${y(v)}" stroke="#e5ebef"/><text x="56" y="${y(v)+4}" text-anchor="end" fill="#627084" font-size="11">${money(v)}</text>`;}
 for(const [p,color] of [[.95,'#dcefed'],[.8,'#9fd6cf']]){let pts=[[x(0),y(data.spot)],...fs.map(f=>[x(f.horizon_sessions),y(interval(f,p).upper_price)]),...fs.slice().reverse().map(f=>[x(f.horizon_sessions),y(interval(f,p).lower_price)])];s+=`<polygon points="${pts.map(p=>p.join(',')).join(' ')}" fill="${color}"/>`;}
 s+=`<line x1="64" y1="${y(data.spot)}" x2="980" y2="${y(data.spot)}" stroke="#627084" stroke-dasharray="4 4"/>`;
 for(let i=0;i<=5;i++){let h=maxh*i/5;s+=`<text x="${x(h)}" y="282" text-anchor="middle" fill="#627084" font-size="11">${Math.round(h)}</text>`;}
 s+='<text x="520" y="308" text-anchor="middle" fill="#627084" font-size="12">Trading sessions ahead</text></svg>';$('fan').innerHTML=s;
}
function render(){
 const selected=data.forecasts[+$('horizon').value], f=shown(selected), original=selected.raw||selected, evidence=selected.calibration, corrected=selected.calibrated||selected;
 const inter=f.intervals.find(v=>Math.abs(v.coverage-.8)<1e-6);
 const priceRange=f=>{const v=f.intervals.find(x=>Math.abs(x.coverage-.8)<1e-6);return v?money(v.lower_price)+' – '+money(v.upper_price):'—';};
 $('status').textContent=$('estimate').value==='raw'?'Original · research estimates':adjusted(selected)?'Correction applied · research':'Original · more evidence needed';
 $('calibration-note').textContent=evidence?evidence.reason+' '+evidence.samples+' completed forecasts / '+evidence.disjoint_windows+' disjoint windows. Required: '+evidence.min_samples+' / '+evidence.min_disjoint_windows+'.'+(evidence.last_label_end?' Latest calibration outcome: '+evidence.last_label_end+'.':'')+(adjusted(selected)?' Historical evidence weight: '+pct(evidence.data_weight)+'. Outcomes outside original support: '+pct(evidence.outside_support_fraction)+'.':''):'No calibration history available.';
 const comparison=[['Finish higher',pct(original.p_up),pct(corrected.p_up)],['Expected return',pct(original.expected_return),pct(corrected.expected_return)],['Central 80% range',priceRange(original),priceRange(corrected)],['Value at risk · loss',pct(original.risk.var_loss),pct(corrected.risk.var_loss)]];
 $('comparison').innerHTML=comparison.map(([name,a,b])=>`<tr><td>${name}</td><td>${a}</td><td>${adjusted(selected)?b:'—'}</td></tr>`).join('');
 $('up').textContent=pct(f.p_up);$('mean').textContent=pct(f.expected_return);$('range').textContent=inter?money(inter.lower_price)+' – '+money(inter.upper_price):'—';$('var').textContent=pct(f.risk.var_loss);
 document.querySelector('#var').previousElementSibling.textContent=pct(f.risk.confidence)+' value at risk · loss';
 const details=[['Expected price',money(f.expected_price)],['Finish lower',pct(f.p_down)],['Finish unchanged',pct(f.p_flat)],['Expected shortfall · loss',pct(f.risk.expected_shortfall_loss)],['Risk confidence',pct(f.risk.confidence)]];
 $('detail').innerHTML=details.map(([k,v])=>`<tr><td>${k}</td><td>${v}</td></tr>`).join('');
 $('thresholds').innerHTML=f.thresholds.map(t=>`<tr><td>${pct(t.return_threshold)}</td><td>${money(t.price_threshold)}</td><td>${pct(t.p_terminal_le)}</td><td>${pct(t.p_terminal_gt)}</td><td>${pct(t.p_touch_or_exceed)}</td><td>${pct(t.p_touch_or_fall_below)}</td></tr>`).join('');
 $('quantiles').innerHTML=f.quantiles.map(q=>`<tr><td>${pct(q.q)}</td><td>${pct(q.return)}</td><td>${money(q.price)}</td></tr>`).join('');
 const tr=f.training, rg=data.regimes;
 const evaluation=$('evaluation-scope').value==='current'?(data.current_feature_evaluation||data.evaluation):data.evaluation;
 const paired=(evaluation?.paired_scores||[]).filter(s=>s.horizon_sessions===f.horizon_sessions);
 const scores=paired.length?paired:(evaluation?.scores||[]).filter(s=>s.horizon_sessions===f.horizon_sessions&&[data.model,'historical'].includes(s.model)&&s.variant!=='calibrated');
 $('validation').hidden=!data.evaluation;
 if(!scores.length){
  $('validation-note').textContent='No completed forecasts match these inputs for this horizon. Select all historical inputs to inspect older evidence.';
  $('scores').innerHTML='';$('score-note').textContent='';$('reliability').textContent='No matching observations.';$('deltas').textContent='No eligible adjusted comparison.';
 }
 if(scores.length){
  $('scores').innerHTML=scores.map(s=>`<tr><td>${s.model===data.model?(s.variant==='calibrated'?'Adjusted':'Original'):'Historical baseline'}</td><td>${s.origins}</td><td>${s.metrics.brier_up.toFixed(4)}</td><td>${s.metrics.crps.toFixed(4)}</td><td>${pct(s.metrics['coverage_0.8'])}</td><td>${pct(s.metrics['width_0.8'])}</td><td>${pct(s.metrics['coverage_0.95'])}</td></tr>`).join('');
  $('validation-note').textContent=(scores[0].first_origin||'')+' to '+(scores[0].last_origin||'')+' · '+(paired.length?'Same dates for all estimates':'Original estimates; no eligible adjusted evaluation')+' · '+(scores[0].overlapping_outcomes?'Overlapping outcomes':'Disjoint outcome windows');
  $('score-note').textContent='Lower Brier and CRPS scores are better. Coverage should approach its stated level, with useful interval widths. '+scores[0].disjoint_windows+' disjoint outcome windows in this comparison; neither overlap removal nor calibration guarantees independent observations.';
  let chart='<svg viewBox="0 0 420 290" role="img" aria-label="Forecast probability compared with observed frequency"><line x1="45" y1="245" x2="385" y2="25" stroke="#adb8c4" stroke-dasharray="4 4"/>';
  for(let i=0;i<=4;i++){const p=i/4;chart+=`<line x1="45" y1="${245-p*220}" x2="385" y2="${245-p*220}" stroke="#edf1f3"/><text x="38" y="${249-p*220}" text-anchor="end" font-size="10" fill="#627084">${pct(p)}</text><text x="${45+p*340}" y="267" text-anchor="middle" font-size="10" fill="#627084">${pct(p)}</text>`;}
  for(const s of scores.filter(s=>s.model===data.model)){const color=s.variant==='calibrated'?'#08796e':'#7d8999';const points=s.reliability_up;chart+=`<polyline fill="none" stroke="${color}" points="${points.map(p=>`${45+p.mean_probability*340},${245-p.observed_frequency*220}`).join(' ')}"/>`;for(const p of points){chart+=`<circle cx="${45+p.mean_probability*340}" cy="${245-p.observed_frequency*220}" r="4" fill="${color}"/><text x="${45+p.mean_probability*340+6}" y="${245-p.observed_frequency*220-6}" font-size="10" fill="${color}">${p.count}</text>`;}}
  $('reliability').innerHTML=chart+'</svg>';
  const delta=(evaluation?.calibration_comparisons||[]).find(s=>s.horizon_sessions===f.horizon_sessions);
  const number=n=>(n>=0?'+':'')+n.toFixed(4);
  const labels={brier_up:'Brier · direction',log_loss_up:'Log loss · direction',crps:'CRPS · closing return',absolute_error:'Absolute mean error',crps_high:'CRPS · highest return',crps_low:'CRPS · lowest return'};
  $('deltas').innerHTML=delta?'<table>'+Object.entries(delta.deltas).map(([k,v])=>`<tr><td>${labels[k]||esc(k)}</td><td>${number(v.mean)}<br><small>${v.interval_95?v.interval_95.map(number).join(' to '):'Insufficient blocks for interval'}</small></td></tr>`).join('')+'</table><p>Block length: '+delta.block_origins+' neighboring forecast dates.</p>':'No eligible later outcomes are available for an adjusted comparison.';
 }
 $('evidence').innerHTML=(rg?`<p>Current regime: <strong>${esc(rg.state)}</strong><br>${rg.paths.toLocaleString()} simulated price paths.</p>`:'')+(tr.training_rows?`<p>${tr.training_rows.toLocaleString()} eligible observations; ${tr.selected_rows.toLocaleString()} used.<br>${esc(tr.training_label_description||'Latest training outcome ended')} ${esc(tr.last_training_label_end)}.</p><p>Features used: ${esc(tr.active_features.join(', ')||'unconditional history')}.</p><p>Unavailable features: ${esc(tr.excluded_features.join(', ')||'none')}.</p>`:'')+(rg&&rg.sparse_cell_fallbacks.length?'<p>Sparse state/transition emissions use broader historical pools; details are recorded in JSON.</p>':'');
 const pts=f.cdf, lo=pts[0].return, hi=pts.at(-1).return, span=hi-lo||.01;
 let s='<svg viewBox="0 0 500 265" role="img" aria-label="Return cumulative distribution">';
 for(let i=0;i<=4;i++){let q=i/4,y=220-q*190;s+=`<line x1="46" y1="${y}" x2="474" y2="${y}" stroke="#e5ebef"/><text x="38" y="${y+4}" text-anchor="end" font-size="11" fill="#627084">${pct(q)}</text>`;}
 s+=`<polyline fill="none" stroke="#08796e" stroke-width="2.5" points="${pts.map(p=>`${46+(p.return-lo)/span*428},${220-p.q*190}`).join(' ')}"/>`;
 for(let i=0;i<=4;i++){let r=lo+span*i/4;s+=`<text x="${46+i/4*428}" y="245" text-anchor="middle" font-size="11" fill="#627084">${pct(r)}</text>`;}
 $('cdf').innerHTML=s+'</svg>';
}
$('horizon').onchange=render;$('evaluation-scope').onchange=render;$('estimate').onchange=()=>{fan();render();};fan();render();
</script></html>'''

"use strict";

const $ = id => document.getElementById(id);
const state = {result: null, busy: false, page: 0, pageSize: 20};
const pct = n => n == null ? "—" : (100 * n).toFixed(2) + "%";
const money = n => n == null ? "—" : new Intl.NumberFormat("en-US", {style: "currency", currency: "USD"}).format(n);
const esc = s => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const splitNames = {all: "All trades", training: "Earlier trades · training", validation: "Later trades · validation", purged: "Crossing cutoff · excluded from selection"};
const exitNames = {take_profit: "Profit target", stop_loss: "Stop loss", time_exit: "Final time exit", remaining_close: "Other leg closed", remaining_time_exit: "Time after first exit", breakeven_stop: "Breakeven stop"};
const earningsNames = {unknown: "Earnings date unknown", inside_planned_window: "Earnings within holding window", outside_planned_window: "Known earnings outside window"};

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function option(value, label) { const el = node("option", label); el.value = value; return el; }
function mode() {
  return document.querySelector('input[name="mode"]:checked').value === "demo" ? "demo" : $("data-source").value;
}
function isSpread(summary) { return summary ? ["ratio_spread", "backspread"].includes(summary.strategy) : $("strategy").value !== "strangle"; }
function strategyName(summary) {
  if (!isSpread(summary)) return "Long strangle";
  const config = summary.structure;
  return `${config.option_type === "call" ? "Call" : "Put"} ${summary.strategy === "backspread" ? "backspread" : "ratio spread"} · buy ${config.long_count} / sell ${config.short_count}`;
}
function updateStrategy(reset = false) {
  const spread = isSpread(), back = $("strategy").value === "backspread", call = $("option-type").value === "call";
  if (reset && spread) { $("long-count").value = back ? 2 : 1; $("short-count").value = back ? 1 : 2; }
  $("spread-controls").hidden = !spread;
  $("remaining-time-field").hidden = spread; $("remaining-leg-field").hidden = spread;
  for (const id of ["option-type", "long-count", "short-count", "capital-basis"]) $(id).disabled = !spread || state.busy;
  for (const id of ["remaining-minutes", "remaining-leg"]) $(id).disabled = spread || state.busy;
  if (spread) $("stop-loss").removeAttribute("max"); else $("stop-loss").max = "99.99";
  const longCount = Number($("long-count").value), shortCount = Number($("short-count").value);
  const validRatio = !spread || (back ? longCount > shortCount : shortCount > longCount);
  $("short-count").setCustomValidity(validRatio ? "" : back ? "Buy more contracts than you sell for a backspread." : "Sell more contracts than you buy for a ratio spread.");
  const longLabel = (call ? "call" : "put") + (longCount === 1 ? "" : "s"), shortLabel = (call ? "call" : "put") + (shortCount === 1 ? "" : "s");
  const risk = back ? "Intact same-expiry contracts have finite expiry loss." : call ? "Uncovered calls create unlimited upside loss." : "Uncovered puts can create large downside losses.";
  $("structure-note").textContent = spread ? `Buy ${$("long-count").value} ${longLabel}, sell ${$("short-count").value} ${shortLabel}. Long strike ${call !== back ? "below" : "above"} short strike. Both legs close together. ${risk} Early assignment and margin are not simulated.` : "Buy one call and one put. Each leg follows its own exit rules.";
  $("target-help").textContent = spread ? `Net package profit as a percentage of reference capital. With ${money(Number($("capital-basis").value))} per unit, 10% means ${money(Number($("capital-basis").value) * .1)} after costs. Stops use the same basis.` : "Comma-separated gains on each option’s purchase price, before fees.";
  $("entry-schema").textContent = "trade_id, symbol, entry_at, exit_at, expiry_at, spot, " + (spread ? "long_contract, short_contract, long_strike, short_strike" : "call_contract, put_contract, call_strike, put_strike");
  const params = new URLSearchParams({strategy: $("strategy").value});
  if (spread) for (const [key, id] of [["option_type", "option-type"], ["long_count", "long-count"], ["short_count", "short-count"], ["capital_basis", "capital-basis"]]) params.set(key, $(id).value);
  for (const name of ["quotes", "entries", "sessions"]) $("example-" + name).href = `/api/strangle/examples/${name}.csv?${params}`;
  $("empty-title").textContent = spread ? "Two legs. One package exit." : "A winning leg is only half the story.";
  $("empty-description").textContent = spread ? "Compare net position returns after the long leg, short leg, bid/ask spread and trading costs." : "See whether each target pays off after the other option’s result, the spread and trading costs.";
  $("flow-long").textContent = spread ? `Buy ${$("long-count").value} ${longLabel}` : "Long call";
  $("flow-short").textContent = spread ? `Sell ${$("short-count").value} ${shortLabel}` : "Long put";
  for (const id of ["flow-long-note", "flow-short-note"]) $(id).textContent = spread ? "Combined target & exit" : "Own target & exit";
  $("strategy-flow").setAttribute("aria-label", spread ? "Buy and sell options together, then close both legs as one package" : "Buy a call and put together, sell them independently, then combine the results");
}
function updateMode() {
  const demo = mode() === "demo";
  $("upload-fields").hidden = demo;
  $("empty-first-title").textContent = mode() === "opend" ? "Choose a stock" : "Start with the demo";
  $("empty-first-note").textContent = mode() === "opend" ? "Load an expiry and select both contracts." : "Check the mechanics with four synthetic trades.";
  $("empty-second-title").textContent = mode() === "opend" ? "Record, then compare" : "Then use market data";
  $("empty-second-note").textContent = mode() === "opend" ? "Collect option quotes to test your exit rules." : "Upload historical option quotes for any US stock.";
  $("csv-fields").hidden = mode() !== "upload"; $("opend-fields").hidden = mode() !== "opend";
  for (const id of ["quotes-file", "trades-file", "sessions-file"]) $(id).required = mode() === "upload";
  $("source-help").textContent = demo ? "Four invented trade paths to explore the controls. These are not results for a real stock." : mode() === "opend" ? "Select a US stock and its listed options through your Moomoo OpenD connection." : "Use historical option quotes for any US stock with standard listed options. No live feed is required.";
  if (!state.busy) $("run-button").textContent = demo ? "Run demo comparison →" : mode() === "opend" ? "Compare recorded quotes →" : "Run comparison →";
  if (typeof OpenDUI !== "undefined") OpenDUI.sync();
}
function error(message) { $("error").textContent = message || ""; $("error").hidden = !message; }
function busy(value, label = "Running comparison…") {
  state.busy = value;
  for (const el of $("strategy-form").elements) el.disabled = value;
  $("saved-runs").disabled = value;
  $("load-run").disabled = value || !$("saved-runs").value;
  $("run-button").textContent = value ? label : mode() === "demo" ? "Run demo comparison →" : "Run comparison →";
  $("results").setAttribute("aria-busy", String(value));
  updateStrategy();
  if (typeof OpenDUI !== "undefined") OpenDUI.sync();
}
function changed() {
  if (state.result) {
    $("result-state").hidden = false;
    $("result-state").textContent = "Settings changed. These results still belong to the saved run; run the comparison again to apply your changes.";
  }
}
async function api(path, options) {
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("The local server is unavailable. Start Market Lab’s server and reload this page."); }
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "The comparison could not be completed.");
  return body;
}
function optionalNumber(id, scale = 1) { return $(id).value.trim() ? Number($(id).value) / scale : null; }
async function requestPayload() {
  const targets = $("targets").value.split(",").map(s => s.trim()).filter(Boolean).map(Number);
  if (!targets.length || targets.length > 10 || targets.some(t => !Number.isFinite(t) || t <= 0) || new Set(targets).size !== targets.length) {
    throw new Error("Enter one to ten different positive target percentages, such as 10, 15.");
  }
  const payload = {
    strategy: $("strategy").value, mode: mode(), targets: targets.map(t => t / 100), validation_date: $("validation-date").value || null,
    symbols: mode() !== "upload" ? [] : $("symbols").value.split(/[,\s]+/).filter(Boolean),
    rules: {
      stop_loss: optionalNumber("stop-loss", 100), remaining_leg: $("remaining-leg").value,
      remaining_max_minutes: optionalNumber("remaining-minutes"), fee_per_contract: Number($("fee").value),
      slippage_per_share: Number($("slippage").value), max_quote_age_seconds: Number($("quote-age").value),
      entry_window_seconds: Number($("entry-window").value), exit_window_seconds: Number($("exit-window").value)
    }
  };
  if (isSpread()) {
    payload.structure = {option_type: $("option-type").value, long_count: Number($("long-count").value), short_count: Number($("short-count").value), capital_basis: Number($("capital-basis").value)};
    delete payload.rules.remaining_leg; delete payload.rules.remaining_max_minutes;
  }
  if (payload.mode === "opend") {
    if (!OpenDUI.recording() || OpenDUI.recording().status === "recording") throw new Error("Select a completed or stopped OpenD recording before comparing targets.");
    payload.recording_id = OpenDUI.recording().id;
  }
  if (payload.mode === "upload") {
    const files = [$("quotes-file").files[0], $("trades-file").files[0], $("sessions-file").files[0]];
    if (files.some(f => !f)) throw new Error("Choose all three files: quotes, trade entries and exchange sessions.");
    if (files.reduce((sum, f) => sum + f.size, 0) > 25 * 1024 * 1024) throw new Error("The combined upload must be below 25 MB.");
    const texts = await Promise.all(files.map(f => f.text()));
    payload.inputs = {quotes: texts[0], trades: texts[1], sessions: texts[2]};
  }
  return payload;
}

$("strategy-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (state.busy) return;
  error(null);
  busy(true);
  try {
    // Freeze controls while reading files so the request matches the shown settings.
    const payload = await requestPayload();
    $("form-state").textContent = "Replaying quotes and comparing the same trade entries…";
    if (state.result) { $("result-state").hidden = false; $("result-state").textContent = "Running a new comparison. Previous results remain visible below."; }
    const result = await api("/api/strangle/run", {method: "POST", headers: {"Content-Type": "application/json", "X-Market-Lab-Token": document.querySelector('meta[name="market-lab-token"]').content}, body: JSON.stringify(payload)});
    showResult(result);
    $("form-state").textContent = "Comparison saved. You can reopen it from Saved comparisons.";
    try { await refreshRuns(result.summary.run_id); }
    catch { $("form-state").textContent = "Comparison saved. Reload the page to refresh the saved-run list."; }
    $("results").scrollIntoView({behavior: "smooth", block: "start"});
  } catch (exc) {
    error(exc.message);
    $("form-state").textContent = "Comparison not completed. Review the message and try again.";
    if (state.result) { $("result-state").hidden = false; $("result-state").textContent = "The new comparison failed. These are the previous saved results."; }
  } finally { busy(false); }
});
$("strategy-form").addEventListener("input", changed);
$("strategy-form").addEventListener("change", changed);
$("strategy-form").addEventListener("invalid", event => { const details = event.target.closest("details"); if (details) details.open = true; }, true);
for (const radio of document.querySelectorAll('input[name="mode"]')) radio.addEventListener("change", updateMode);

$("strategy").addEventListener("change", () => updateStrategy(true));
for (const id of ["option-type", "long-count", "short-count", "capital-basis"]) $(id).addEventListener("input", () => updateStrategy());

function scores() { return state.result.summary.scores.filter(row => row.split === $("split-filter").value); }
function filteredLedger() {
  return state.result.ledger.filter(row => row.split === $("split-filter").value && (!$("stock-filter").value || row.symbol === $("stock-filter").value));
}
function metric(row) { return $("stock-filter").value ? row.by_symbol[$("stock-filter").value] || {trades: 0} : row.paired_metrics; }
function showResult(result) {
  state.result = result; state.page = 0;
  const summary = result.summary;
  $("empty-state").hidden = true; $("results").hidden = false; $("result-state").hidden = true;
  const demo = summary.source === "synthetic_mechanics_only";
  const spread = isSpread(summary);
  const opend = summary.source === "moomoo_opend_recording";
  $("source-badge").textContent = demo ? "Synthetic demo" : opend ? "OpenD recording" : "Uploaded quotes";
  $("source-note").textContent = demo ? "Synthetic demonstration. These invented prices test the mechanics; they do not establish a profitable target or predict any stock’s performance." : opend ? "Replay of locally recorded OpenD snapshots. Sampling can miss moves between observations; this is not a forecast or a full historical options dataset." : "Historical quote replay. Results depend on the accuracy and coverage of your uploaded files. Missing exits stay incomplete.";
  $("result-title").textContent = (summary.input_symbols || []).map(s => s.replace(/^US\./, "")).join(", ") + " · " + strategyName(summary);
  $("hit-heading").textContent = spread ? "Package target hit" : "Both targets hit";
  $("long-exit-heading").textContent = spread ? "Long exit" : "Call exit";
  $("short-exit-heading").textContent = spread ? "Short exit" : "Put exit";
  $("result-basis").textContent = spread ? `Targets and returns use net package P/L ÷ reference capital (${money(summary.structure.capital_basis)} per unit). This is not margin or maximum loss. ` + (summary.strategy === "ratio_spread" && summary.structure.option_type === "call" ? "This call ratio spread has unlimited upside loss." : "See each trade’s intact-contract expiry loss in View legs.") : "Targets apply to each leg’s purchase premium before fees; position returns use the combined entry debit including entry fees.";
  $("run-meta").textContent = `${summary.input_trades} entries · ${summary.targets.length} targets · Saved ${new Date(summary.created_at).toLocaleString()}`;
  const splits = [...new Set(summary.scores.map(s => s.split))];
  $("split-filter").replaceChildren(...splits.map(s => option(s, splitNames[s] || s)));
  if (splits.includes("validation")) $("split-filter").value = "validation";
  $("stock-filter").replaceChildren(option("", "All stocks"), ...(summary.input_symbols || []).map(s => option(s, s.replace(/^US\./, ""))));
  $("csv-download").href = result.downloads.trades; $("json-download").href = result.downloads.summary;
  const labels = {input_rows: "Quote rows supplied", usable_session_rows: "Usable in-session rows", invalid_price_or_size_rows: "Invalid prices or sizes", stale_rows: "Stale quote rows", outside_session_rows: "Outside-session rows"};
  $("quality").replaceChildren(...Object.entries(summary.data_quality).map(([key, value]) => { const item = node("p", labels[key] || key); item.append(node("b", value.toLocaleString())); return item; }));
  const rules = summary.rules;
  const settings = [
    ["Profit targets", summary.targets.map(pct).join(", ")], ["Stop loss", rules.stop_loss == null ? "None" : pct(rules.stop_loss)],
    ...(!spread ? [["Remaining leg", {hold: "Keep its rules", close: "Close it", breakeven: "Add breakeven stop"}[rules.remaining_leg]],
    ["Time after first exit", rules.remaining_max_minutes == null ? "No extra limit" : rules.remaining_max_minutes + " minutes"]] : [["Strategy", strategyName(summary)], ["Reference capital per unit", money(summary.structure.capital_basis)], ["Exit policy", "Close all legs together"]]),
    ["Fee per contract per side", money(rules.fee_per_contract)], ["Slippage per share", money(rules.slippage_per_share)],
    ["Maximum quote age", rules.max_quote_age_seconds + " seconds"], ["Entry / exit retry", rules.entry_window_seconds + " / " + rules.exit_window_seconds + " seconds"],
    ["Validation starts", summary.validation_start || "No validation split"], ["Bootstrap seed", summary.seed]
  ];
  $("run-settings").replaceChildren(...settings.flatMap(([key, value]) => [node("dt", key), node("dd", value)]));
  $("assumptions").replaceChildren(...summary.notes.map(note => node("li", note)));
  render();
}
function render() {
  if (!state.result) return;
  const summary = state.result.summary, rows = scores(), ledger = filteredLedger();
  const entryIds = new Set(ledger.map(r => r.trade_id)), pairedIds = new Set(ledger.filter(r => r.paired_eligible).map(r => r.trade_id));
  $("entry-count").textContent = entryIds.size; $("paired-count").textContent = pairedIds.size; $("excluded-count").textContent = entryIds.size - pairedIds.size;
  let note = summary.selected_target_from_training == null ? "No target was selected. Add a validation date to choose on earlier trades and evaluate on later trades." : `Selected on earlier trades across all stocks: ${pct(summary.selected_target_from_training)}. The target was chosen by mean net return before the cutoff; later results did not affect that choice.`;
  if (summary.validation_start && summary.selected_target_from_training == null) note = "No target could be selected: there are no matched, completed training trades before this cutoff.";
  if ($("split-filter").value === "purged") note += " These trades cross the cutoff and are excluded from target selection and validation.";
  $("selection-note").textContent = note;
  $("score-rows").replaceChildren(...rows.map(row => {
    const m = metric(row), tr = node("tr");
    [pct(row.take_profit), m.trades, pct(m.mean_net_return), money(m.mean_net_pnl), pct(m.position_win_rate), pct(isSpread(summary) ? m.package_target_hit_rate : m.both_targets_hit_rate), pct(m.worst_5pct_mean_return)].forEach((value, i) => tr.append(node("td", value, i === 2 && m.mean_net_return != null ? (m.mean_net_return >= 0 ? "positive" : "negative") : "")));
    return tr;
  }));
  $("comparison-note").textContent = pairedIds.size ? "The same completed entries are used for every target. All figures describe this selected period and stock filter. Investigate excluded trades before drawing conclusions." : "No entries completed for every target in this view. Inspect the trade outcomes for skipped entries or missing exits; no return is inferred for them.";
  renderChart(rows); renderIntervals(summary); renderLedger(ledger); renderEarnings(ledger);
}
function renderChart(rows) {
  const values = rows.map(r => ({target: r.take_profit, value: metric(r).mean_net_return})).filter(r => r.value != null);
  if (!values.length) { $("return-chart").replaceChildren(node("p", "No matched completed returns to chart.", "hint")); return; }
  let low = Math.min(0, ...values.map(r => r.value)), high = Math.max(0, ...values.map(r => r.value));
  if (low === high) { low = -.01; high = .01; }
  const x = value => 130 + (value - low) / (high - low) * 375, zero = x(0), height = values.length * 46 + 42;
  let svg = `<svg viewBox="0 0 630 ${height}" role="img" aria-label="Average net return by profit target"><line x1="${zero}" y1="3" x2="${zero}" y2="${height - 28}" stroke="#b8c7d2"/>`;
  values.forEach((r, i) => { const y = 9 + i * 46, end = x(r.value); svg += `<text x="5" y="${y + 18}" fill="#4c6274" font-size="12">${esc(pct(r.target))} target</text><rect x="${Math.min(end, zero)}" y="${y}" width="${Math.max(1, Math.abs(end - zero))}" height="27" rx="4" fill="${r.value < 0 ? "#cc8178" : "#4b9f90"}"/><text x="521" y="${y + 18}" fill="#344b60" font-size="12">${esc(pct(r.value))}</text>`; });
  svg += `<text x="130" y="${height - 5}" fill="#8494a4" font-size="10">${esc(pct(low))}</text><text x="505" y="${height - 5}" text-anchor="end" fill="#8494a4" font-size="10">${esc(pct(high))}</text></svg>`;
  $("return-chart").innerHTML = svg;
}
function renderIntervals(summary) {
  const container = $("intervals"); container.replaceChildren();
  if ($("stock-filter").value) { container.append(node("p", "Interval estimates are calculated across all stocks in the run. Select All stocks to see them.")); return; }
  const comparisons = summary.paired_differences[$("split-filter").value] || [];
  if (!comparisons.length) { container.append(node("p", "No matched target comparison is available for this period.")); return; }
  for (const row of comparisons) {
    const interval = row.interval_95 ? `Approximate 95% interval: ${(100 * row.interval_95[0]).toFixed(2)} to ${(100 * row.interval_95[1]).toFixed(2)} percentage points.` : "Not enough trades for an interval (at least 30 paired trades and five blocks are required).";
    container.append(node("p", `${pct(row.target)} versus ${pct(row.baseline_target)}: ${(100 * row.mean_net_return_difference).toFixed(2)} percentage points in mean net return. ${interval}`));
  }
}
function renderLedger(ledger) {
  const spread = isSpread(state.result.summary), legs = spread ? ["long", "short"] : ["call", "put"];
  const count = Math.max(1, Math.ceil(ledger.length / state.pageSize));
  state.page = Math.min(state.page, count - 1);
  $("ledger-rows").replaceChildren(...ledger.slice(state.page * state.pageSize, (state.page + 1) * state.pageSize).map(row => {
    const tr = node("tr"), name = node("td", row.trade_id); name.append(node("small", row.symbol)); tr.append(name, node("td", pct(row.take_profit)));
    const status = node("td"); status.append(node("span", row.status, "status-badge " + row.status));
    if (!row.paired_eligible) status.append(node("small", "Excluded from pairing"));
    tr.append(status, node("td", exitNames[row[legs[0] + "_exit_reason"]] || (row.status === "skipped" ? "Not entered" : "Open")), node("td", exitNames[row[legs[1] + "_exit_reason"]] || (row.status === "skipped" ? "Not entered" : "Open")), node("td", money(row.net_pnl), row.net_pnl == null ? "" : row.net_pnl >= 0 ? "positive" : "negative"), node("td", pct(row.net_return)));
    const details = node("details"); details.append(node("summary", "View legs"));
    for (const leg of legs) {
      details.append(node("p", `${leg[0].toUpperCase() + leg.slice(1)}${spread ? " × " + row[leg + "_quantity"] : ""}: ${row[leg + "_contract"]}. Entry ${money(row[leg + "_entry_price"])}; exit ${money(row[leg + "_exit_price"])}; net P/L ${money(row[leg + "_net_pnl"])}.`));
      if (row[leg + "_exit_at"]) details.append(node("p", "Exited " + row[leg + "_exit_at"]));
    }
    if (spread) {
      details.append(node("p", `Entry cash flow: ${money(row.entry_cashflow)} (positive = credit). Reference capital: ${money(row.capital_basis)}.`));
      details.append(node("p", `Intact-contract maximum expiry loss: ${row.expiry_loss_type === "unlimited" ? "Unlimited" : row.max_expiry_loss == null ? "Not entered" : money(row.max_expiry_loss)}. Includes entry fees; excludes exit, assignment and exercise costs.`));
    }
    details.append(node("p", `Entry: ${row.entry_at || "Not entered"}. Planned final exit: ${row.planned_exit_at}.`));
    if (row.issue) details.append(node("p", row.issue === "missing_executable_exit" ? "No executable quote completed the exit within the allowed window." : "No simultaneous executable entry pair was available."));
    const cell = node("td"); cell.append(details); tr.append(cell); return tr;
  }));
  $("page-label").textContent = `${ledger.length} outcomes · Page ${state.page + 1} of ${count}`;
  $("previous-page").disabled = state.page === 0; $("next-page").disabled = state.page >= count - 1;
}
function renderEarnings(ledger) {
  const groups = new Map();
  for (const row of ledger.filter(r => r.paired_eligible)) {
    const key = JSON.stringify([row.earnings_group, row.take_profit]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row.net_return);
  }
  $("earnings-rows").replaceChildren(...[...groups].map(([key, values]) => {
    const [group, target] = JSON.parse(key), tr = node("tr");
    for (const value of [earningsNames[group] || group, pct(target), values.length, pct(values.reduce((a, b) => a + b, 0) / values.length)]) tr.append(node("td", value));
    return tr;
  }));
}

for (const id of ["split-filter", "stock-filter"]) $(id).addEventListener("change", () => { state.page = 0; render(); });
$("previous-page").addEventListener("click", () => { state.page--; renderLedger(filteredLedger()); });
$("next-page").addEventListener("click", () => { state.page++; renderLedger(filteredLedger()); });
async function refreshRuns(selected = "") {
  const runs = await api("/api/strangle/runs");
  $("saved-runs").replaceChildren(option("", runs.length ? "Choose a saved comparison" : "No saved comparisons yet"), ...runs.map(run => option(run.run_id, `${strategyName(run)} · ${run.source === "synthetic_mechanics_only" ? "Demo" : (run.input_symbols || []).join(", ")} · ${new Date(run.created_at).toLocaleString()}`)));
  if (selected) $("saved-runs").value = selected;
  $("load-run").disabled = state.busy || !$("saved-runs").value;
}
$("saved-runs").addEventListener("change", () => { $("load-run").disabled = state.busy || !$("saved-runs").value; });
$("load-run").addEventListener("click", async () => {
  if (!$("saved-runs").value || state.busy) return;
  busy(true); error(null);
  try {
    const result = await api("/api/strangle/runs/" + encodeURIComponent($("saved-runs").value));
    const summary = result.summary, demo = summary.source === "synthetic_mechanics_only";
    document.querySelector(`input[name="mode"][value="${demo ? "demo" : "upload"}"]`).checked = true;
    $("strategy").value = isSpread(summary) ? summary.strategy : "strangle";
    if (isSpread(summary)) {
      for (const [id, key] of [["option-type", "option_type"], ["long-count", "long_count"], ["short-count", "short_count"], ["capital-basis", "capital_basis"]]) $(id).value = summary.structure[key];
    }
    $("data-source").value = summary.source === "moomoo_opend_recording" ? "opend" : "upload";
    if (summary.recording_id) await OpenDUI.restore(summary.recording_id);
    $("symbols").value = demo ? "" : (summary.input_symbols || []).join(", ");
    for (const id of ["quotes-file", "trades-file", "sessions-file"]) $(id).value = "";
    $("targets").value = summary.targets.map(t => Number((100 * t).toFixed(6))).join(", ");
    $("stop-loss").value = summary.rules.stop_loss == null ? "" : summary.rules.stop_loss * 100;
    const map = {"remaining-leg": "remaining_leg", "remaining-minutes": "remaining_max_minutes", fee: "fee_per_contract", slippage: "slippage_per_share", "quote-age": "max_quote_age_seconds", "entry-window": "entry_window_seconds", "exit-window": "exit_window_seconds"};
    for (const [id, key] of Object.entries(map)) $(id).value = summary.rules[key] ?? (key === "remaining_leg" ? "hold" : "");
    $("validation-date").value = summary.validation_start ? summary.validation_start.slice(0, 10) : "";
    updateStrategy(); updateMode(); showResult(result);
    $("form-state").textContent = demo ? "Saved demo settings restored." : summary.recording_id ? "Saved OpenD recording and settings restored." : "Saved settings restored. Re-select the source files to run again.";
  } catch (exc) { error(exc.message); }
  finally { busy(false); }
});
$("data-source").addEventListener("change", () => { updateMode(); changed(); });
updateStrategy(); updateMode();
refreshRuns().catch(exc => error(exc.message));

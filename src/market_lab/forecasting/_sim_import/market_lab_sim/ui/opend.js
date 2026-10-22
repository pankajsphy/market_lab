"use strict";

const OpenDUI = (() => {
  let chain = null, preview = null, selected = null, pollTimer = null;
  const decimal = n => n == null ? "—" : Number(n).toLocaleString("en-US", {maximumFractionDigits: 4});
  const post = (path, data) => api(path, {method: "POST", headers: {"Content-Type": "application/json", "X-Market-Lab-Token": document.querySelector('meta[name="market-lab-token"]').content}, body: JSON.stringify(data)});
  const get = (path, data) => api(path + "?" + new URLSearchParams(data));
  function status(text) { $("opend-status").textContent = text; }
  function active() { return selected?.status === "recording"; }
  function selectedPair() { return Boolean(chain && $("opend-first").value && $("opend-second").value); }
  function config() {
    return {strategy: $("strategy").value, structure: isSpread() ? {option_type: $("option-type").value,
      long_count: Number($("long-count").value), short_count: Number($("short-count").value), capital_basis: Number($("capital-basis").value)} : {},
      symbol: $("opend-stock").value, expiry: $("opend-expiry").value,
      first_contract: $("opend-first").value, second_contract: $("opend-second").value};
  }
  function sync() {
    const locked = state.busy || active();
    for (const id of ["data-source", "strategy", "opend-query", "opend-stock", "opend-search"]) $(id).disabled = locked;
    for (const id of ["opend-minutes", "opend-units"]) $(id).disabled = locked || mode() !== "opend";
    for (const radio of document.querySelectorAll('input[name="mode"]')) radio.disabled = locked;
    for (const id of ["option-type", "long-count", "short-count", "capital-basis"]) $(id).disabled = locked || !isSpread();
    $("saved-runs").disabled = locked; $("load-run").disabled = locked || !$("saved-runs").value;
    $("opend-load-stock").disabled = locked || !$("opend-stock").value;
    $("opend-expiry").disabled = locked || $("opend-expiry").options.length < 2;
    $("opend-load-chain").disabled = locked || !$("opend-expiry").value;
    for (const id of ["opend-first", "opend-second"]) $(id).disabled = locked || !chain;
    $("opend-preview").disabled = locked || !selectedPair();
    $("opend-record").disabled = locked || !selectedPair();
    $("opend-stop").hidden = !active(); $("opend-stop").disabled = state.busy;
    $("opend-recordings").disabled = locked;
    $("opend-use").disabled = locked || !$("opend-recordings").value;
    $("run-button").disabled = state.busy || active() || (mode() === "opend" && !selected);
    if (!state.busy && mode() === "opend") $("run-button").textContent = "Compare recorded quotes →";
    $("opend-market").hidden = mode() !== "opend" || !preview;
    if (!state.result) $("empty-state").hidden = mode() === "opend" && Boolean(preview);
  }
  async function work(label, action) {
    if (state.busy) return;
    error(null); status(label); busy(true, label);
    try { await action(); }
    catch (exc) { error(exc.message); status(exc.message); $("error").scrollIntoView({behavior: "smooth", block: "center"}); }
    finally { busy(false); }
  }
  function clearRecording() {
    if (active()) return;
    selected = null; $("opend-recordings").value = ""; $("opend-record-status").textContent = ""; $("opend-downloads").hidden = true;
  }
  function clearPreview() { preview = null; changed(); sync(); }
  function clearChain() {
    chain = null; clearPreview(); clearRecording();
    for (const id of ["opend-first", "opend-second"]) $(id).replaceChildren(option("", "Load contracts first"));
    sync();
  }
  function contracts() {
    const spread = isSpread(), kind = $("option-type").value;
    $("opend-first-label").textContent = spread ? "Long contract · buy" : "Call contract · buy";
    $("opend-second-label").textContent = spread ? "Short contract · sell" : "Put contract · buy";
    const firstValue = $("opend-first").value, secondValue = $("opend-second").value;
    const candidates = chain?.contracts || [];
    const firstList = candidates.filter(c => spread ? c.option_type === kind : c.option_type === "call" && c.strike > chain.spot);
    const label = c => `${c.option_type === "call" ? "Call" : "Put"} ${money(c.strike)} · ${c.code.replace(/^US\./, "")}`;
    $("opend-first").replaceChildren(option("", "Choose first contract"), ...firstList.map(c => option(c.code, label(c))));
    if (firstList.some(c => c.code === firstValue)) $("opend-first").value = firstValue;
    const first = candidates.find(c => c.code === $("opend-first").value);
    const longLower = (kind === "call") === ($("strategy").value === "ratio_spread");
    const secondList = candidates.filter(c => spread ? c.option_type === kind && c.code !== first?.code && (!first || (longLower ? c.strike > first.strike : c.strike < first.strike)) : c.option_type === "put" && c.strike < chain.spot);
    $("opend-second").replaceChildren(option("", "Choose second contract"), ...secondList.map(c => option(c.code, label(c))));
    if (secondList.some(c => c.code === secondValue)) $("opend-second").value = secondValue;
    sync();
  }
  function renderPreview() {
    if (!preview) return;
    $("opend-market-title").textContent = `${preview.symbol.replace(/^US\./, "")} · ${preview.expiry} expiry`;
    $("opend-market-time").textContent = `Stock ${money(preview.spot)} · received ${new Date(preview.observed_at).toLocaleString()}. Source times below are US Eastern.`;
    const spread = isSpread();
    $("opend-quote-rows").replaceChildren(...preview.quotes.map((q, index) => {
      const c = preview.contracts[index], row = node("tr"), label = node("td", `${spread ? (index === 0 ? "Buy" : "Sell") : "Buy"} ${c.option_type} ${money(c.strike)}`);
      label.append(node("small", q.contract), node("small", q.source_update_time || "No source time"));
      if (q.quality_issue) label.append(node("small", q.quality_issue.replaceAll("_", " "), "negative"));
      row.append(label);
      for (const value of [money(q.bid), money(q.ask), `${decimal(q.bid_size)} / ${decimal(q.ask_size)}`, q.iv_percent == null ? "—" : decimal(q.iv_percent) + "%", decimal(q.delta), decimal(q.gamma), decimal(q.theta), decimal(q.vega), decimal(q.open_interest), decimal(q.volume)]) row.append(node("td", value));
      return row;
    }));
    const [first, second] = preview.quotes, units = Number($("opend-units").value) || 1;
    const buys = spread ? Number($("long-count").value) : 1, sells = spread ? Number($("short-count").value) : 1;
    const costs = (buys + sells) * Number($("fee").value) * units;
    const slip = Number($("slippage").value);
    const amount = first.ask == null || (spread ? second.bid : second.ask) == null ? null : units * 100 * (buys * (first.ask + slip) + (spread ? -sells * (second.bid - slip) : second.ask + slip)) + costs;
    $("opend-entry-estimate").textContent = amount == null ? "Entry cost unavailable: one or more required quotes are missing." : `Indicative entry ${amount >= 0 ? "debit" : "credit"}: ${money(Math.abs(amount))} for ${units} unit${units === 1 ? "" : "s"}, including entry fees and selected slippage. This snapshot estimate is not an execution or a target comparison.`;
    sync();
  }
  async function refreshHistory(chosen) {
    const records = await api("/api/opend/recordings");
    $("opend-recordings").replaceChildren(option("", records.length ? "Choose a quote recording" : "No recordings yet"), ...records.map(r => option(r.id, `${r.symbol.replace(/^US\./, "")} · ${r.strategy.replaceAll("_", " ")} · ${r.status} · ${new Date(r.created_at).toLocaleString()}`)));
    if (chosen) $("opend-recordings").value = chosen;
    const running = records.find(r => r.status === "recording");
    if (running && !selected) await restore(running.id);
    sync();
  }
  function renderRecording() {
    if (!selected) return;
    $("opend-record-status").textContent = `${selected.symbol.replace(/^US\./, "")} · ${selected.status} · ${selected.samples} sample${selected.samples === 1 ? "" : "s"} / ${selected.quote_rows} quote rows. Planned final exit ${new Date(selected.planned_exit_at).toLocaleString()}; recording ends after the 60-second retry window. ${selected.quality_issues ? selected.quality_issues + " quote quality issues. " : ""}${selected.error || ""}`;
    $("opend-downloads").hidden = false;
    for (const name of ["quotes", "entries", "sessions"]) $("opend-" + name + "-download").href = `/api/opend/recordings/${selected.id}/${name}.csv`;
    sync();
  }
  function poll() {
    clearTimeout(pollTimer);
    if (!active()) return;
    const id = selected.id;
    pollTimer = setTimeout(async () => {
      try {
        const record = await api("/api/opend/recordings/" + id);
        if (selected?.id !== id) return;
        selected = record; renderRecording();
        if (!active()) await refreshHistory(id);
      } catch (exc) { $("opend-record-status").textContent = exc.message + " Rechecking recording status…"; }
      poll();
    }, 3000);
  }
  async function restore(id) {
    selected = await api("/api/opend/recordings/" + id);
    $("strategy").value = selected.strategy;
    for (const [key, field] of [["option_type", "option-type"], ["long_count", "long-count"], ["short_count", "short-count"], ["capital_basis", "capital-basis"]]) if (selected.structure[key] != null) $(field).value = selected.structure[key];
    $("opend-units").value = selected.quantity;
    document.querySelector('input[name="mode"][value="upload"]').checked = true; $("data-source").value = "opend";
    preview = null; chain = null;
    $("opend-stock").replaceChildren(option(selected.symbol, selected.symbol.replace(/^US\./, "")));
    $("opend-expiry").replaceChildren(option("", "Load expiries to start a new recording"));
    for (const field of ["opend-first", "opend-second"]) $(field).replaceChildren(option("", "Recorded contracts shown below"));
    $("opend-stock-note").textContent = `Recording: ${selected.contracts.map(c => c.code).join(" + ")} · expiry ${selected.expiry}.`;
    updateStrategy(); updateMode(); renderRecording(); poll();
  }
  function init() {
    $("opend-search").addEventListener("click", () => work("Searching US stocks…", async () => {
      const result = await get("/api/opend/stocks", {query: $("opend-query").value});
      clearChain(); $("opend-expiry").replaceChildren(option("", "Load a stock first")); $("opend-stock-note").textContent = "";
      $("opend-stock").replaceChildren(option("", result.stocks.length ? "Select a US stock" : "No matching US stocks"), ...result.stocks.map(s => option(s.symbol, `${s.symbol.replace(/^US\./, "")} · ${s.name}`)));
      if (result.stocks.length === 1 || result.stocks[0]?.symbol === "US." + $("opend-query").value.trim().toUpperCase().replace(/^US\./, "")) $("opend-stock").value = result.stocks[0].symbol;
      status(result.stocks.length ? "Choose a stock and load its available option expiries." : "No matches. Try a ticker such as AAPL or NFLX.");
    }));
    $("opend-query").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); $("opend-search").click(); } });
    $("opend-stock").addEventListener("change", () => { clearChain(); $("opend-expiry").replaceChildren(option("", "Load a stock first")); $("opend-stock-note").textContent = ""; sync(); });
    $("opend-load-stock").addEventListener("click", () => work("Loading option expiries…", async () => {
      clearChain();
      const result = await get("/api/opend/expiries", {symbol: $("opend-stock").value});
      $("opend-stock-note").textContent = `${result.name} · last ${money(result.spot)} · source ${result.stock_updated_at || "time unavailable"} ET`;
      $("opend-expiry").replaceChildren(option("", result.expiries.length ? "Choose an expiry" : "No listed option expiries"), ...result.expiries.map(d => option(d, d)));
      status(result.expiries.length ? "Choose an expiry, then load its contracts." : "No option expiries were returned for this stock.");
    }));
    $("opend-expiry").addEventListener("change", clearChain);
    $("opend-load-chain").addEventListener("click", () => work("Loading option contracts…", async () => {
      clearChain(); chain = await get("/api/opend/chain", {symbol: $("opend-stock").value, expiry: $("opend-expiry").value});
      contracts(); status(chain.warning || `${chain.contracts.length} standard contracts loaded. Choose both legs and refresh their quotes.`);
    }));
    $("opend-first").addEventListener("change", () => { clearRecording(); clearPreview(); contracts(); });
    $("opend-second").addEventListener("change", () => { clearRecording(); clearPreview(); });
    $("opend-preview").addEventListener("click", () => work("Refreshing selected option quotes…", async () => {
      preview = await post("/api/opend/preview", config()); renderPreview(); $("opend-market").scrollIntoView({behavior: "smooth", block: "start"}); status("Selected quotes loaded. Record new observations to run a target comparison.");
    }));
    for (const id of ["strategy", "option-type", "long-count", "short-count", "capital-basis"]) $(id).addEventListener("change", () => { clearRecording(); clearPreview(); contracts(); });
    for (const id of ["fee", "slippage"]) $(id).addEventListener("input", renderPreview);
    $("opend-units").addEventListener("input", () => { clearRecording(); renderPreview(); sync(); });
    $("opend-record").addEventListener("click", () => work("Starting quote recording…", async () => {
      selected = await post("/api/opend/recordings/start", {...config(), duration_minutes: Number($("opend-minutes").value), quantity: Number($("opend-units").value)});
      renderRecording(); poll(); await refreshHistory(selected.id); status("Recording started. Both contracts are sampled locally; no orders are placed.");
    }));
    $("opend-stop").addEventListener("click", () => work("Stopping quote recording…", async () => {
      selected = await post("/api/opend/recordings/stop", {recording_id: selected.id}); clearTimeout(pollTimer); renderRecording(); await refreshHistory(selected.id); status("Recording stopped. Its original planned exit remains unchanged.");
    }));
    $("opend-recordings").addEventListener("change", sync);
    $("opend-use").addEventListener("click", () => work("Loading recorded quotes…", async () => { await restore($("opend-recordings").value); status("Recorded quotes selected. You can now compare profit targets."); }));
    refreshHistory().catch(exc => status(exc.message)); sync();
  }
  return {init, sync, restore, recording: () => selected};
})();
OpenDUI.init();

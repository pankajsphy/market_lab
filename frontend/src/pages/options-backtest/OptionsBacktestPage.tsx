import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useDocumentTitle } from "../../useDocumentTitle";
import {
  BASIS_NAMES, backtestApi, entryColumns, money, strategyName, type Catalog, type Mode, type Preview, type Recording,
  type RunListing, type RunResult, type Strategy, type StrategySpec, type Structure,
} from "./api";
import LegDiagram from "./LegDiagram";
import OpenDPanel from "./OpenDPanel";
import OpenDQuotes from "./OpenDQuotes";
import Results from "./Results";
import "../../styles/sim.css";

// Option strategies replayed against option quotes: the same entries and exit
// rules for every profit target, so the targets are compared on identical
// trades. The look and wording are market_lab_sim's original page; the
// strategies come from the backend catalog (options/backtest/catalog.py).

const DEFAULT_STRUCTURE: Structure = { option_type: null, long_count: null, short_count: null, capital_basis: 1000 };
const MAX_UPLOAD = 25 * 1024 * 1024;

export default function OptionsBacktestPage() {
  useDocumentTitle("Options strategies");
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [strategy, setStrategy] = useState<Strategy>("strangle");
  const [structure, setStructure] = useState<Structure>(DEFAULT_STRUCTURE);
  const [view, setView] = useState<"demo" | "data">("demo");
  const [source, setSource] = useState<"opend" | "upload">("opend");
  const [symbols, setSymbols] = useState("");
  const [files, setFiles] = useState<{ quotes?: File; trades?: File; sessions?: File }>({});
  const [targets, setTargets] = useState("10, 15");
  const [stopLoss, setStopLoss] = useState("");
  const [remainingMinutes, setRemainingMinutes] = useState("");
  const [remainingLeg, setRemainingLeg] = useState("hold");
  const [validationDate, setValidationDate] = useState("");
  const [fee, setFee] = useState(0.65);
  const [slippage, setSlippage] = useState(0);
  const [quoteAge, setQuoteAge] = useState(60);
  const [entryWindow, setEntryWindow] = useState(60);
  const [exitWindow, setExitWindow] = useState(60);
  const [recording, setRecording] = useState<Recording | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [units, setUnits] = useState(1);
  const [result, setResult] = useState<RunResult | null>(null);
  const [stale, setStale] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunListing[]>([]);
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formState, setFormState] = useState("Each target uses the same entries and exit rules.");

  const specs = useMemo(() => Object.fromEntries((catalog?.strategies ?? []).map((s) => [s.key, s])), [catalog]);
  const spec: StrategySpec | undefined = specs[strategy];
  const mode: Mode = view === "demo" ? "demo" : source;
  const strangle = !spec || spec.independent_exits;
  const custom = !!spec?.custom_counts;
  const back = strategy === "backspread";
  const call = structure.option_type !== "put";
  const longCount = structure.long_count ?? 1, shortCount = structure.short_count ?? 1;
  const ratioOk = !custom || (back ? longCount > shortCount : shortCount > longCount);
  const recordingActive = recording?.status === "recording";

  const refreshRuns = (select = "") => backtestApi.runs().then((r) => { setRuns(r); if (select) setSaved(select); });
  useEffect(() => {
    backtestApi.strategies().then(setCatalog).catch((e) => setError((e as Error).message));
    refreshRuns().catch((e) => setError((e as Error).message));
  }, []);

  // "Settings changed" means the form no longer matches the settings that
  // produced the result on screen -- so the result remembers them. (An effect
  // on the settings would also fire when a saved run restores them.)
  const settingsKey = JSON.stringify([strategy, structure, mode, symbols, targets, stopLoss, remainingMinutes, remainingLeg,
                                      validationDate, fee, slippage, quoteAge, entryWindow, exitWindow, recording?.id]);
  const [resultKey, setResultKey] = useState<string | null>(null);
  useEffect(() => { if (result) setResultKey(settingsKey); }, [result]);  // the render that shows a result fixes its key
  const changed = result && resultKey !== null && resultKey !== settingsKey
    ? "Settings changed. These results belong to the saved run; run again to apply your changes." : null;

  // What the backend's structure accepts: nothing for the strangle, the ratio
  // for ratio spreads and backspreads, reference capital only where it is the basis.
  const structureOut = (s: StrategySpec | undefined, value: Structure): Partial<Structure> | null => {
    if (!s || s.key === "strangle") return null;
    if (s.custom_counts) return { option_type: value.option_type ?? "call", long_count: value.long_count, short_count: value.short_count, capital_basis: value.capital_basis };
    return s.return_basis === "capital" ? { capital_basis: value.capital_basis } : {};
  };

  const chooseStrategy = (next: Strategy) => {
    setStrategy(next);
    const nextSpec = specs[next];
    setStructure((s) => nextSpec?.custom_counts
      ? { ...s, option_type: s.option_type ?? "call", long_count: next === "backspread" ? 2 : 1, short_count: next === "backspread" ? 1 : 2 }
      : { ...s, option_type: null, long_count: null, short_count: null });
    setRecording(null);   // a recording replays only with the strategy it was recorded with
    setPreview(null);
  };
  const pickRecording = (r: Recording | null) => {
    setRecording(r);
    if (r) {
      setStrategy(r.strategy);
      setStructure((s) => ({ ...s, ...r.structure } as Structure));
    }
  };

  const payload = async () => {
    const t = targets.split(",").map((x) => x.trim()).filter(Boolean).map(Number);
    if (!t.length || t.length > 10 || t.some((x) => !Number.isFinite(x) || x <= 0) || new Set(t).size !== t.length) {
      throw new Error("Enter one to ten different positive target percentages, such as 10, 15.");
    }
    if (!ratioOk) throw new Error(back ? "Buy more contracts than you sell for a backspread." : "Sell more contracts than you buy for a ratio spread.");
    const opt = (v: string, scale = 1) => (v.trim() ? Number(v) / scale : null);
    const body: Record<string, unknown> = {
      strategy, mode, targets: t.map((x) => x / 100), validation_date: validationDate || null,
      symbols: mode === "upload" ? symbols.split(/[,\s]+/).filter(Boolean) : [],
      rules: {
        stop_loss: opt(stopLoss, 100), fee_per_contract: fee, slippage_per_share: slippage,
        max_quote_age_seconds: quoteAge, entry_window_seconds: entryWindow, exit_window_seconds: exitWindow,
        ...(strangle ? { remaining_leg: remainingLeg, remaining_max_minutes: opt(remainingMinutes) } : {}),
      },
    };
    const out = structureOut(spec, structure);
    if (out) body.structure = out;
    if (mode === "opend") {
      if (!recording || recording.status === "recording") throw new Error("Choose a completed or stopped OpenD recording first.");
      body.recording_id = recording.id;
    }
    if (mode === "upload") {
      const list = [files.quotes, files.trades, files.sessions];
      if (list.some((f) => !f)) throw new Error("Choose all three files: quotes, trade entries and exchange sessions.");
      if (list.reduce((sum, f) => sum + (f as File).size, 0) > MAX_UPLOAD) throw new Error("The combined upload must be below 25 MB.");
      const [quotes, trades, sessions] = await Promise.all(list.map((f) => (f as File).text()));
      body.inputs = { quotes, trades, sessions };
    }
    return body;
  };

  const run = async () => {
    setError(null); setBusy(true);
    setFormState("Replaying quotes and comparing the same trade entries…");
    try {
      const r = await backtestApi.run(await payload());
      setResult(r); setStale(null);
      setFormState("Comparison saved. Reopen it any time from Saved comparisons.");
      await refreshRuns(r.summary.run_id).catch(() => undefined);
      document.getElementById("s-results")?.scrollIntoView({ block: "start", behavior: "smooth" });
    } catch (e) {
      setError((e as Error).message);
      setFormState("Comparison not completed.");
      if (result) setStale("The new comparison failed. These are the previous results.");
    } finally { setBusy(false); }
  };

  const open = async () => {
    if (!saved) return;
    setError(null); setBusy(true);
    try {
      const r = await backtestApi.load(saved);
      const s = r.summary;
      setStrategy(s.strategy ?? "strangle");
      setStructure({ ...DEFAULT_STRUCTURE, ...(s.structure ?? {}) });
      setView(s.source === "synthetic_mechanics_only" ? "demo" : "data");
      if (s.source !== "synthetic_mechanics_only") setSource(s.source === "moomoo_opend_recording" ? "opend" : "upload");
      if (s.recording_id) pickRecording(await backtestApi.recording(s.recording_id));
      setSymbols(s.source === "synthetic_mechanics_only" ? "" : s.input_symbols.join(", "));
      setTargets(s.targets.map((t) => Number((100 * t).toFixed(6))).join(", "));
      setStopLoss(s.rules.stop_loss == null ? "" : String(Number(s.rules.stop_loss) * 100));
      setRemainingLeg(String(s.rules.remaining_leg ?? "hold"));
      setRemainingMinutes(s.rules.remaining_max_minutes == null ? "" : String(s.rules.remaining_max_minutes));
      setFee(Number(s.rules.fee_per_contract)); setSlippage(Number(s.rules.slippage_per_share));
      setQuoteAge(Number(s.rules.max_quote_age_seconds));
      setEntryWindow(Number(s.rules.entry_window_seconds)); setExitWindow(Number(s.rules.exit_window_seconds));
      setValidationDate(s.validation_start ? s.validation_start.slice(0, 10) : "");
      setResult(r); setStale(null);
      setFormState(s.source === "user_supplied_contract_quotes" ? "Settings restored. Re-select the source files to run again." : "Saved settings restored.");
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };

  const out = structureOut(spec, structure);
  const exampleParams: Record<string, string> = Object.fromEntries(
    Object.entries({ strategy, ...(out ?? {}) }).filter(([, v]) => v != null).map(([k, v]) => [k, String(v)]));
  const plural = (n: number) => `${call ? "call" : "put"}${n === 1 ? "" : "s"}`;
  const structureNote = !spec ? "" : strangle
    ? "Buy one call and one put. Each leg follows its own exit rules."
    : custom
      ? `Buy ${longCount} ${plural(longCount)}, sell ${shortCount} ${plural(shortCount)}; long strike ${call !== back ? "below" : "above"} the short. All legs close together. ${back ? "Intact same-expiry contracts have finite expiry loss." : call ? "Uncovered calls create unlimited upside loss." : "Uncovered puts can create large downside losses."} Early assignment and margin are not simulated.`
      : `${spec.description} All legs close together; returns are measured against the ${BASIS_NAMES[spec.return_basis]}. Early assignment and margin are not simulated.`;
  const targetHelp = strangle ? "Comma-separated gains on each option’s purchase price, before fees."
    : spec?.return_basis === "capital"
      ? `Net package profit as a share of reference capital: with ${money(structure.capital_basis)} per unit, 10% is ${money(structure.capital_basis * 0.1)} after costs.`
      : spec?.return_basis === "debit" ? "Net package profit as a share of the net debit paid, after costs."
        : "Net package profit as a share of each trade’s maximum loss at expiry, after costs.";
  const sourceHelp = mode === "demo"
    ? (strategy === "strangle" || custom
      ? "Four invented trade paths to explore the controls. These are not results for a real stock."
      : "Forty synthetic trades, priced with Black-Scholes on an invented stock, to explore the controls. These are not results for a real stock.")
    : mode === "opend" ? "Choose a US stock and its listed options through your OpenD connection, record quotes, then compare."
      : "Historical option quotes for any US stock with standard listed options. Daily stock prices alone are insufficient.";

  return (
    <div className="sim">
      <div className="s-workspace">
        <div className="s-page-heading">
          <div>
            <Link className="s-back" to="/options">← Options</Link>
            <p className="s-eyebrow">Options research</p>
            <h1>Options strategies</h1>
            <p className="s-muted">Compare strangles, straddles, vertical spreads, butterflies, condors and calendars with historical option quotes.</p>
          </div>
          <span className="s-pill">US equity options</span>
        </div>

        <div className="s-workspace-grid">
          <aside>
            <form className="s-panel s-settings" onSubmit={(e) => { e.preventDefault(); if (!busy) void run(); }}
                  onInvalidCapture={(e) => (e.target as HTMLElement).closest("details")?.setAttribute("open", "")}>
              <div className="s-section-heading"><h2>Set up a comparison</h2><span className="s-step">01</span></div>
              <fieldset disabled={busy}>
                <label htmlFor="s-strategy">Strategy</label>
                <select id="s-strategy" value={strategy} disabled={recordingActive || !catalog} onChange={(e) => chooseStrategy(e.target.value)}>
                  {!catalog && <option value="strangle">Loading strategies…</option>}
                  {catalog?.groups.map((g) => (
                    <optgroup key={g} label={g}>
                      {catalog.strategies.filter((s) => s.group === g).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                    </optgroup>
                  ))}
                </select>
                {custom && (
                  <>
                    <label htmlFor="s-type">Option type</label>
                    <select id="s-type" value={structure.option_type ?? "call"}
                            onChange={(e) => { setStructure({ ...structure, option_type: e.target.value as "call" | "put" }); setRecording(null); setPreview(null); }}>
                      <option value="call">Calls</option><option value="put">Puts</option></select>
                    <div className="s-field-grid">
                      <div><label htmlFor="s-long">Contracts bought</label>
                        <input id="s-long" type="number" min={1} step={1} required value={longCount}
                               onChange={(e) => { setStructure({ ...structure, long_count: Number(e.target.value) }); setPreview(null); }} /></div>
                      <div><label htmlFor="s-short">Contracts sold</label>
                        <input id="s-short" type="number" min={1} step={1} required value={shortCount}
                               onChange={(e) => { setStructure({ ...structure, short_count: Number(e.target.value) }); setPreview(null); }} /></div>
                    </div>
                    <p className="s-hint">Counts per spread unit. Entry-file quantity multiplies both legs.</p>
                    {!ratioOk && <p className="s-message s-warning">{back ? "Buy more contracts than you sell for a backspread." : "Sell more contracts than you buy for a ratio spread."}</p>}
                  </>
                )}
                {spec && !strangle && spec.return_basis === "capital" && (
                  <>
                    <label htmlFor="s-capital">Reference capital per unit <span className="s-unit">$</span></label>
                    <input id="s-capital" type="number" min={0.01} step="any" required value={structure.capital_basis}
                           onChange={(e) => setStructure({ ...structure, capital_basis: Number(e.target.value) })} />
                    <p className="s-hint">Used for targets, stops and returns. This is not a margin requirement or a loss limit.</p>
                  </>
                )}
                {structureNote && <p className="s-structure-note">{structureNote}</p>}

                <fieldset className="s-mode-picker" disabled={recordingActive}>
                  <legend className="s-sr-only">Data source</legend>
                  {([["demo", "Synthetic demo"], ["data", "Your data"]] as const).map(([v, l]) => (
                    <label key={v}><input type="radio" name="s-mode" value={v} checked={view === v} onChange={() => setView(v)} /><span>{l}</span></label>
                  ))}
                </fieldset>
                <p className="s-hint">{sourceHelp}</p>

                {view === "data" && (
                  <>
                    <label htmlFor="s-source">Data source</label>
                    <select id="s-source" value={source} disabled={recordingActive} onChange={(e) => setSource(e.target.value as "opend" | "upload")}>
                      <option value="opend">Moomoo OpenD</option><option value="upload">Upload CSV files</option>
                    </select>
                  </>
                )}
              </fieldset>

              {mode === "opend" && spec && (
                <OpenDPanel spec={spec} structure={{ ...structure, ...(out ?? {}) } as Structure} disabled={busy} recording={recording}
                            units={units} onUnits={setUnits} onPreview={setPreview} onRecording={pickRecording} onError={setError} />
              )}

              <fieldset disabled={busy}>
                {mode === "upload" && (
                  <>
                    <label htmlFor="s-symbols">US stocks <span className="s-optional">optional</span></label>
                    <input id="s-symbols" type="text" value={symbols} placeholder="AAPL, MSFT, NFLX" autoComplete="off" onChange={(e) => setSymbols(e.target.value)} />
                    <p className="s-hint">Leave blank to include every stock in your entries.</p>
                    {([["quotes", "Option quotes", "Historical contract bids, asks and sizes."],
                       ["trades", "Trade entries", "Contracts, strikes, entry and final exit times."],
                       ["sessions", "Exchange sessions", "Actual opens and closes, including holidays."]] as const).map(([k, l, hint]) => (
                      <div className="s-file-field" key={k}><label htmlFor={`s-${k}`}>{l}</label>
                        <input id={`s-${k}`} type="file" accept=".csv,text/csv" onChange={(e) => setFiles((f) => ({ ...f, [k]: e.target.files?.[0] }))} />
                        <small>{hint}</small></div>))}
                    <p className="s-hint">Up to 25 MB combined. Files are processed by this local server. Daily stock prices alone are insufficient.</p>
                  </>
                )}

                <details className="s-input-help">
                  <summary>Input formats &amp; sample files</summary>
                  <p>Every timestamp needs a timezone offset. The sample files contain synthetic data.</p>
                  <ul>
                    <li><a href={backtestApi.exampleUrl("quotes", exampleParams)} download>Quotes sample</a>: <code>timestamp, contract, bid, ask, bid_size, ask_size</code>. Optional <code>quote_at</code> identifies the original quote time.</li>
                    <li><a href={backtestApi.exampleUrl("entries", exampleParams)} download>Entries sample</a>: <code>{spec ? entryColumns(spec) : ""}</code>. Optional <code>quantity, earnings_at</code>.</li>
                    <li><a href={backtestApi.exampleUrl("sessions", exampleParams)} download>Sessions sample</a>: <code>open_at, close_at</code>.</li>
                  </ul>
                  <p>Use standard 100-share contracts{spec?.time_spread ? "; the later leg may expire after the near one" : " with the same expiry"}, selected using information available at entry. Choose a final exit before {spec?.time_spread ? "the near" : ""} expiry. Blank earnings timestamps mean unknown.</p>
                </details>
                <div className="s-rule-divider" />

                <label htmlFor="s-targets">Profit targets <span className="s-unit">%</span></label>
                <input id="s-targets" type="text" required value={targets} aria-describedby="s-target-help" onChange={(e) => setTargets(e.target.value)} />
                <p id="s-target-help" className="s-hint">{targetHelp}</p>
                <div className="s-field-grid">
                  <div><label htmlFor="s-stop">Stop loss <span className="s-unit">%</span></label>
                    <input id="s-stop" type="number" min={0.01} max={strangle ? 99.99 : undefined} step="any" placeholder="No stop"
                           value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} /></div>
                  {strangle && (
                    <div><label htmlFor="s-remmin">Time after first exit <span className="s-unit">min</span></label>
                      <input id="s-remmin" type="number" min={0.01} step="any" placeholder="No extra limit"
                             value={remainingMinutes} onChange={(e) => setRemainingMinutes(e.target.value)} /></div>
                  )}
                </div>
                {strangle && (
                  <>
                    <label htmlFor="s-remleg">After the first leg exits</label>
                    <select id="s-remleg" value={remainingLeg} onChange={(e) => setRemainingLeg(e.target.value)}>
                      <option value="hold">Keep the remaining leg’s rules</option>
                      <option value="close">Close the remaining leg</option>
                      <option value="breakeven">Add a breakeven stop</option>
                    </select>
                  </>
                )}
                <label htmlFor="s-val">Validation begins <span className="s-optional">optional</span></label>
                <input id="s-val" type="date" value={validationDate} aria-describedby="s-val-help" onChange={(e) => setValidationDate(e.target.value)} />
                <p id="s-val-help" className="s-hint">US Eastern date. Choose a target on earlier trades, then evaluate it on later trades.</p>
                <details className="s-advanced">
                  <summary>Trading costs &amp; quote handling</summary>
                  <div className="s-field-grid">
                    <div><label htmlFor="s-fee">Fee per contract, per side <span className="s-unit">$</span></label>
                      <input id="s-fee" type="number" min={0} step="any" required value={fee} onChange={(e) => setFee(Number(e.target.value))} /></div>
                    <div><label htmlFor="s-slip">Slippage per share <span className="s-unit">$</span></label>
                      <input id="s-slip" type="number" min={0} step="any" required value={slippage} onChange={(e) => setSlippage(Number(e.target.value))} /></div>
                  </div>
                  <p className="s-hint">The actual bid/ask spread is included. Fees are an editable assumption; slippage is an additional cost.</p>
                  <label htmlFor="s-age">Maximum quote age <span className="s-unit">seconds</span></label>
                  <input id="s-age" type="number" min={0} step="any" required value={quoteAge} onChange={(e) => setQuoteAge(Number(e.target.value))} />
                  <div className="s-field-grid">
                    <div><label htmlFor="s-entry">Entry retry window <span className="s-unit">seconds</span></label>
                      <input id="s-entry" type="number" min={0} step="any" required value={entryWindow} onChange={(e) => setEntryWindow(Number(e.target.value))} /></div>
                    <div><label htmlFor="s-exit">Exit retry window <span className="s-unit">seconds</span></label>
                      <input id="s-exit" type="number" min={0} step="any" required value={exitWindow} onChange={(e) => setExitWindow(Number(e.target.value))} /></div>
                  </div>
                </details>
                <button type="submit" className="s-button s-primary" disabled={busy || recordingActive || (mode === "opend" && !recording) || !catalog}>
                  {busy ? "Running…" : mode === "demo" ? "Run demo comparison" : mode === "opend" ? "Compare recorded quotes" : "Run comparison"}
                  <span aria-hidden="true">→</span>
                </button>
                <p className="s-hint s-form-state" role="status" aria-live="polite">{formState}</p>
              </fieldset>
            </form>

            <section className="s-panel s-saved-panel">
              <h2>Saved comparisons</h2>
              <label className="s-sr-only" htmlFor="s-saved">Choose a saved comparison</label>
              <select id="s-saved" value={saved} disabled={busy} onChange={(e) => setSaved(e.target.value)}>
                <option value="">{runs.length ? "Choose a saved comparison" : "No saved comparisons yet"}</option>
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {strategyName(specs[r.strategy ?? "strangle"], r.structure, r.strategy ?? "strangle")} · {r.source === "synthetic_mechanics_only" ? "Demo" : r.input_symbols.join(", ")} · {new Date(r.created_at).toLocaleString()}
                  </option>))}
              </select>
              <button type="button" className="s-button s-secondary" disabled={busy || !saved} onClick={() => void open()}>Open saved result</button>
              <p className="s-hint">Runs are saved locally with their settings and input fingerprints.</p>
            </section>
          </aside>

          <div className="s-results-column" id="s-results">
            {error && <p className="s-message s-error" role="alert">{error}</p>}
            {mode === "opend" && preview && spec && (
              <OpenDQuotes preview={preview} spec={spec} structure={{ ...structure, ...(out ?? {}) } as Structure}
                           fee={fee} slippage={slippage} units={units} />
            )}
            {result
              ? <Results key={result.summary.run_id} result={result} spec={specs[result.summary.strategy ?? "strangle"]} stale={stale ?? changed} />
              : spec && !(mode === "opend" && preview) && <LegDiagram spec={spec} structure={structure} mode={mode} />}
          </div>
        </div>
        <footer className="s-footer"><span className="s-live">Local research</span> · historical quote replay, not a forecast. No orders are placed.</footer>
      </div>
    </div>
  );
}

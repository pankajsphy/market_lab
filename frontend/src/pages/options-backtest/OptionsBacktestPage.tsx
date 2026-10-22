import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Callout, Page, PageHeader, Panel, QuietNote, Section } from "../../components/ui/primitives";
import { useDocumentTitle } from "../../useDocumentTitle";
import {
  backtestApi, isSpread, money, strategyName, type Mode, type Recording, type RunListing, type RunResult,
  type Strategy, type Structure,
} from "./api";
import OpenDPanel from "./OpenDPanel";
import Results from "./Results";

// Long strangles, ratio spreads and backspreads, replayed against option
// quotes: the same entries and exit rules for every profit target, so the
// targets are compared on identical trades. Brought in from market_lab_sim's
// standalone page; the engines and their rules are unchanged.

const DEFAULT_STRUCTURE: Structure = { option_type: "call", long_count: 1, short_count: 2, capital_basis: 1000 };
const MAX_UPLOAD = 25 * 1024 * 1024;

export default function OptionsBacktestPage() {
  useDocumentTitle("Strategy backtests");
  const [strategy, setStrategy] = useState<Strategy>("strangle");
  const [structure, setStructure] = useState<Structure>(DEFAULT_STRUCTURE);
  const [mode, setMode] = useState<Mode>("demo");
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
  const [result, setResult] = useState<RunResult | null>(null);
  const [stale, setStale] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunListing[]>([]);
  const [saved, setSaved] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formState, setFormState] = useState("Each target uses the same entries and exit rules.");

  const spread = isSpread(strategy);
  const call = structure.option_type === "call";
  const back = strategy === "backspread";
  const ratioOk = !spread || (back ? structure.long_count > structure.short_count : structure.short_count > structure.long_count);

  const refreshRuns = (select = "") => backtestApi.runs().then((r) => { setRuns(r); if (select) setSaved(select); });
  useEffect(() => { refreshRuns().catch((e) => setError((e as Error).message)); }, []);
  // "Settings changed" means the form no longer matches the settings that
  // produced the result on screen -- so the result remembers them. (An effect
  // on the settings would also fire when a saved run restores them.)
  const settingsKey = JSON.stringify([strategy, structure, mode, symbols, targets, stopLoss, remainingMinutes, remainingLeg,
                                      validationDate, fee, slippage, quoteAge, entryWindow, exitWindow, recording?.id]);
  const [resultKey, setResultKey] = useState<string | null>(null);
  useEffect(() => { if (result) setResultKey(settingsKey); }, [result]);  // the render that shows a result fixes its key
  const changed = result && resultKey !== null && resultKey !== settingsKey
    ? "Settings changed. These results belong to the saved run; run again to apply your changes." : null;

  const chooseStrategy = (next: Strategy) => {
    setStrategy(next);
    if (isSpread(next)) setStructure((s) => ({ ...s, long_count: next === "backspread" ? 2 : 1, short_count: next === "backspread" ? 1 : 2 }));
  };
  // A recording can only be compared with the strategy and ratio it was recorded with.
  const useRecording = (r: Recording | null) => {
    setRecording(r);
    if (r) {
      setStrategy(r.strategy);
      if (isSpread(r.strategy)) setStructure((s) => ({ ...s, ...r.structure } as Structure));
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
        ...(spread ? {} : { remaining_leg: remainingLeg, remaining_max_minutes: opt(remainingMinutes) }),
      },
    };
    if (spread) body.structure = structure;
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
      setStrategy(isSpread(s.strategy) ? s.strategy! : "strangle");
      if (s.structure) setStructure(s.structure);
      setMode(s.source === "synthetic_mechanics_only" ? "demo" : s.source === "moomoo_opend_recording" ? "opend" : "upload");
      if (s.recording_id) useRecording(await backtestApi.recording(s.recording_id));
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

  const exampleParams: Record<string, string> = spread
    ? { strategy, option_type: structure.option_type, long_count: String(structure.long_count),
        short_count: String(structure.short_count), capital_basis: String(structure.capital_basis) }
    : { strategy };
  const longLabel = `${call ? "call" : "put"}${structure.long_count === 1 ? "" : "s"}`;
  const shortLabel = `${call ? "call" : "put"}${structure.short_count === 1 ? "" : "s"}`;

  return (
    <Page>
      <PageHeader
        back={<Link className="back-link" to="/options">← Options</Link>}
        eyebrow="Options research"
        title="Strategy backtests"
        subtitle="Compare profit targets for long strangles, ratio spreads and backspreads on recorded or uploaded option quotes."
      />
      {error && <Callout tone="bad">{error}</Callout>}
      <div className="backtest-grid">
        <div className="stack">
          <Panel title="Set up a comparison">
            <Section>
              <form className="form-grid" onSubmit={(e) => { e.preventDefault(); if (!busy) void run(); }}>
                <fieldset className="form-grid" disabled={busy} style={{ border: 0, padding: 0, margin: 0 }}>
                  <div className="form-field">
                    <label htmlFor="bt-strategy">Strategy</label>
                    <select id="bt-strategy" className="input" value={strategy} disabled={recording?.status === "recording"}
                            onChange={(e) => chooseStrategy(e.target.value as Strategy)}>
                      <option value="strangle">Long strangle</option>
                      <option value="ratio_spread">Ratio spread</option>
                      <option value="backspread">Backspread</option>
                    </select>
                  </div>
                  {spread && (
                    <>
                      <div className="form-row">
                        <div className="form-field"><label htmlFor="bt-type">Option type</label>
                          <select id="bt-type" className="input" value={structure.option_type}
                                  onChange={(e) => setStructure({ ...structure, option_type: e.target.value as "call" | "put" })}>
                            <option value="call">Calls</option><option value="put">Puts</option></select></div>
                        <div className="form-field"><label htmlFor="bt-long">Contracts bought</label>
                          <input id="bt-long" type="number" min={1} step={1} value={structure.long_count}
                                 onChange={(e) => setStructure({ ...structure, long_count: Number(e.target.value) })} /></div>
                        <div className="form-field"><label htmlFor="bt-short">Contracts sold</label>
                          <input id="bt-short" type="number" min={1} step={1} value={structure.short_count}
                                 onChange={(e) => setStructure({ ...structure, short_count: Number(e.target.value) })} /></div>
                      </div>
                      <div className="form-field"><label htmlFor="bt-capital">Reference capital per unit ($)</label>
                        <input id="bt-capital" type="number" min={0.01} step="any" value={structure.capital_basis}
                               onChange={(e) => setStructure({ ...structure, capital_basis: Number(e.target.value) })} />
                        <QuietNote>Used for targets, stops and returns. Not a margin requirement or a loss limit.</QuietNote></div>
                      {!ratioOk && <Callout tone="warn">{back ? "Buy more contracts than you sell for a backspread." : "Sell more contracts than you buy for a ratio spread."}</Callout>}
                    </>
                  )}
                  <QuietNote>{spread
                    ? `Buy ${structure.long_count} ${longLabel}, sell ${structure.short_count} ${shortLabel}; long strike ${call !== back ? "below" : "above"} the short. Both legs close together. ${back ? "Intact same-expiry contracts have finite expiry loss." : call ? "Uncovered calls create unlimited upside loss." : "Uncovered puts can create large downside losses."} Early assignment and margin are not simulated.`
                    : "Buy one call and one put. Each leg follows its own exit rules."}</QuietNote>

                  <div className="form-field">
                    <span className="form-field-label">Data</span>
                    <div className="segmented" role="radiogroup" aria-label="Data source">
                      {([["demo", "Synthetic demo"], ["opend", "Moomoo OpenD"], ["upload", "Upload CSVs"]] as const).map(([m, l]) => (
                        <button key={m} type="button" role="radio" aria-checked={mode === m} className={mode === m ? "on" : ""}
                                disabled={recording?.status === "recording"} onClick={() => setMode(m)}>{l}</button>))}
                    </div>
                    <QuietNote>{mode === "demo" ? "Four invented trade paths to explore the controls. Not results for a real stock."
                      : mode === "opend" ? "Select a US stock and its listed options through your OpenD connection, record quotes, then compare."
                        : "Historical option quotes for any US stock with standard listed options. Daily stock prices alone are not enough."}</QuietNote>
                  </div>

                  {mode === "upload" && (
                    <div className="form-grid">
                      <div className="form-field"><label htmlFor="bt-symbols">US stocks (optional)</label>
                        <input id="bt-symbols" className="input" value={symbols} placeholder="AAPL, MSFT" onChange={(e) => setSymbols(e.target.value)} />
                        <QuietNote>Blank includes every stock in the entries file.</QuietNote></div>
                      {([["quotes", "Option quotes", "Historical contract bids, asks and sizes."],
                         ["trades", "Trade entries", "Contracts, strikes, entry and final exit times."],
                         ["sessions", "Exchange sessions", "Actual opens and closes, including holidays."]] as const).map(([k, l, hint]) => (
                        <div className="form-field" key={k}><label htmlFor={`bt-${k}`}>{l}</label>
                          <input id={`bt-${k}`} type="file" accept=".csv,text/csv"
                                 onChange={(e) => setFiles((f) => ({ ...f, [k]: e.target.files?.[0] }))} />
                          <QuietNote>{hint}</QuietNote></div>))}
                      <details className="evidence"><summary>Input formats &amp; sample files</summary>
                        <ul className="plain-list">
                          <li><a href={backtestApi.exampleUrl("quotes", exampleParams)} download>Quotes sample</a>: timestamp, contract, bid, ask, bid_size, ask_size</li>
                          <li><a href={backtestApi.exampleUrl("entries", exampleParams)} download>Entries sample</a>: trade_id, symbol, entry_at, exit_at, expiry_at, spot, {spread ? "long_contract, short_contract, long_strike, short_strike" : "call_contract, put_contract, call_strike, put_strike"}</li>
                          <li><a href={backtestApi.exampleUrl("sessions", exampleParams)} download>Sessions sample</a>: open_at, close_at</li>
                        </ul>
                        <QuietNote>Every timestamp needs a timezone offset. Use standard 100-share contracts with one expiry, chosen with information available at entry; exit before expiry.</QuietNote>
                      </details>
                    </div>
                  )}
                </fieldset>

                {mode === "opend" && (
                  <OpenDPanel strategy={strategy} structure={structure} fee={fee} slippage={slippage} disabled={busy}
                              recording={recording} onRecording={useRecording} onError={setError} />
                )}

                <fieldset className="form-grid" disabled={busy} style={{ border: 0, padding: 0, margin: 0 }}>
                  <div className="form-field"><label htmlFor="bt-targets">Profit targets (%)</label>
                    <input id="bt-targets" className="input" value={targets} onChange={(e) => setTargets(e.target.value)} />
                    <QuietNote>{spread
                      ? `Net package profit as a share of reference capital: with ${money(structure.capital_basis)} per unit, 10% is ${money(structure.capital_basis * 0.1)} after costs.`
                      : "Comma-separated gains on each option’s purchase price, before fees."}</QuietNote></div>
                  <div className="form-row">
                    <div className="form-field"><label htmlFor="bt-stop">Stop loss (%)</label>
                      <input id="bt-stop" type="number" min={0.01} max={spread ? undefined : 99.99} step="any" placeholder="No stop"
                             value={stopLoss} onChange={(e) => setStopLoss(e.target.value)} /></div>
                    {!spread && (
                      <div className="form-field"><label htmlFor="bt-remmin">Time after first exit (min)</label>
                        <input id="bt-remmin" type="number" min={0.01} step="any" placeholder="No extra limit"
                               value={remainingMinutes} onChange={(e) => setRemainingMinutes(e.target.value)} /></div>
                    )}
                  </div>
                  {!spread && (
                    <div className="form-field"><label htmlFor="bt-remleg">After the first leg exits</label>
                      <select id="bt-remleg" className="input" value={remainingLeg} onChange={(e) => setRemainingLeg(e.target.value)}>
                        <option value="hold">Keep the remaining leg’s rules</option>
                        <option value="close">Close the remaining leg</option>
                        <option value="breakeven">Add a breakeven stop</option>
                      </select></div>
                  )}
                  <div className="form-field"><label htmlFor="bt-val">Validation begins (optional)</label>
                    <input id="bt-val" type="date" value={validationDate} onChange={(e) => setValidationDate(e.target.value)} />
                    <QuietNote>US Eastern date. A target is chosen on earlier trades, then judged on later ones.</QuietNote></div>
                  <details className="evidence"><summary>Trading costs &amp; quote handling</summary>
                    <div className="form-grid" style={{ marginTop: 10 }}>
                      <div className="form-row">
                        <div className="form-field"><label htmlFor="bt-fee">Fee per contract, per side ($)</label>
                          <input id="bt-fee" type="number" min={0} step="any" value={fee} onChange={(e) => setFee(Number(e.target.value))} /></div>
                        <div className="form-field"><label htmlFor="bt-slip">Slippage per share ($)</label>
                          <input id="bt-slip" type="number" min={0} step="any" value={slippage} onChange={(e) => setSlippage(Number(e.target.value))} /></div>
                      </div>
                      <div className="form-row">
                        <div className="form-field"><label htmlFor="bt-age">Max quote age (s)</label>
                          <input id="bt-age" type="number" min={0} step="any" value={quoteAge} onChange={(e) => setQuoteAge(Number(e.target.value))} /></div>
                        <div className="form-field"><label htmlFor="bt-entry">Entry retry (s)</label>
                          <input id="bt-entry" type="number" min={0} step="any" value={entryWindow} onChange={(e) => setEntryWindow(Number(e.target.value))} /></div>
                        <div className="form-field"><label htmlFor="bt-exit">Exit retry (s)</label>
                          <input id="bt-exit" type="number" min={0} step="any" value={exitWindow} onChange={(e) => setExitWindow(Number(e.target.value))} /></div>
                      </div>
                      <QuietNote>The real bid/ask spread is always included. Fees are an editable assumption; slippage is added on top.</QuietNote>
                    </div>
                  </details>
                  <button type="submit" className="btn primary"
                          disabled={busy || recording?.status === "recording" || (mode === "opend" && !recording)}>
                    {busy ? "Running…" : mode === "demo" ? "Run demo comparison" : mode === "opend" ? "Compare recorded quotes" : "Run comparison"}
                  </button>
                  <p className="hint" role="status" aria-live="polite">{formState}</p>
                </fieldset>
              </form>
            </Section>
          </Panel>

          <Panel title="Saved comparisons">
            <Section>
              <div className="button-row">
                <select className="input" aria-label="Choose a saved comparison" value={saved} disabled={busy} onChange={(e) => setSaved(e.target.value)}>
                  <option value="">{runs.length ? "Choose a saved comparison" : "No saved comparisons yet"}</option>
                  {runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {strategyName(r.strategy, r.structure)} · {r.source === "synthetic_mechanics_only" ? "Demo" : r.input_symbols.join(", ")} · {new Date(r.created_at).toLocaleString()}
                    </option>))}
                </select>
                <button type="button" className="btn small" disabled={busy || !saved} onClick={() => void open()}>Open</button>
              </div>
            </Section>
          </Panel>
        </div>

        <div className="stack">
          {result ? <Results key={result.summary.run_id} result={result} stale={stale ?? changed} /> : (
            <Panel title={spread ? "Two legs, one package exit" : "A winning leg is only half the story"}>
              <Section>
                <p className="page-subtitle">{spread
                  ? "Compare net position returns after the long leg, the short leg, the bid/ask spread and trading costs."
                  : "See whether each target pays off after the other option’s result, the spread and trading costs."}</p>
                <ol className="plain-list">
                  <li>{mode === "opend" ? "Choose a stock, an expiry and both contracts." : "Start with the demo to check the mechanics on four synthetic trades."}</li>
                  <li>{mode === "opend" ? "Record quotes, then compare targets on the recording." : "Then use real quotes: record them through OpenD or upload historical CSVs."}</li>
                </ol>
              </Section>
            </Panel>
          )}
        </div>
      </div>
    </Page>
  );
}

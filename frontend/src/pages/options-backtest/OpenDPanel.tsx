import { useEffect, useRef, useState } from "react";
import {
  backtestApi, legsOf, money, type Chain, type Contract, type Preview, type Recording, type StrategySpec, type Structure,
} from "./api";

// Read-only OpenD: find a stock, pick a contract for each leg that fits the
// strategy, look at their quotes, and record ~10-second snapshots to replay
// later. Nothing here places an order. Past bid/ask paths cannot be rebuilt
// from option candles, which is why a comparison needs a recording at all.

type Leg = ReturnType<typeof legsOf>[number];

/** Whether `c` can fill `leg`, given the legs already chosen: the strategy's strike rules, checked as you pick. */
function fits(spec: StrategySpec, structure: Structure, leg: Leg, c: Contract, picked: Record<string, Contract | undefined>, spot: number) {
  if (c.option_type !== leg.option_type) return false;
  if (spec.key === "strangle") return leg.option_type === "call" ? c.strike > spot : c.strike < spot;
  const compare = (x: number, op: string, y: number) => (op === "<" ? x < y : op === "=" ? x === y : x !== y);
  for (const [a, op, b] of spec.strikes) {
    if (a === leg.name && picked[b] && !compare(c.strike, op, picked[b]!.strike)) return false;
    if (b === leg.name && picked[a] && !compare(picked[a]!.strike, op, c.strike)) return false;
  }
  if (spec.custom_counts) {
    // The bought leg sits nearer the money in a ratio spread, further out in a backspread.
    const longLower = (structure.option_type === "call") === (spec.key === "ratio_spread");
    const other = picked[leg.name === "long" ? "short" : "long"];
    if (other && (c.strike === other.strike || (leg.name === "long") !== (longLower ? c.strike < other.strike : c.strike > other.strike))) return false;
  }
  return true;
}

export default function OpenDPanel({ spec, structure, disabled, recording, units, onUnits, onPreview, onRecording, onError }: {
  spec: StrategySpec; structure: Structure; disabled: boolean; recording: Recording | null; units: number;
  onUnits: (n: number) => void; onPreview: (p: Preview | null) => void; onRecording: (r: Recording | null) => void;
  onError: (m: string | null) => void;
}) {
  const legs = legsOf(spec, structure);
  const [query, setQuery] = useState("AAPL");
  const [stocks, setStocks] = useState<{ symbol: string; name: string }[]>([]);
  const [stock, setStock] = useState("");
  const [stockNote, setStockNote] = useState("");
  const [expiries, setExpiries] = useState<string[]>([]);
  const [expiry, setExpiry] = useState("");
  const [backExpiry, setBackExpiry] = useState("");
  const [chains, setChains] = useState<{ front?: Chain; back?: Chain }>({});
  const [chosen, setChosen] = useState<{ key: string; picks: Record<string, string> }>({ key: "", picks: {} });
  const [minutes, setMinutes] = useState(5);
  const [history, setHistory] = useState<Recording[]>([]);
  const [choice, setChoice] = useState("");
  const [status, setStatus] = useState("Search a stock, choose an expiry, then select a contract for each leg.");
  const [busy, setBusy] = useState(false);
  const poll = useRef<number | null>(null);

  const active = recording?.status === "recording";
  const locked = disabled || busy || active;
  // A different strategy or ratio needs different contracts, so picks belong to the structure they were made for.
  const structureKey = JSON.stringify([spec.key, structure.option_type, structure.long_count, structure.short_count]);
  const picks = chosen.key === structureKey ? chosen.picks : {};
  const setPicks = (update: (p: Record<string, string>) => Record<string, string>) =>
    setChosen({ key: structureKey, picks: update(picks) });

  const refreshHistory = async (chosen?: string) => {
    const list = await backtestApi.recordings();
    setHistory(list);
    if (chosen) setChoice(chosen);
    const running = list.find((r) => r.status === "recording");
    if (running && !recording) onRecording(await backtestApi.recording(running.id));
  };
  useEffect(() => { refreshHistory().catch((e) => setStatus((e as Error).message)); }, []);  // once

  // While recording, re-read it every 3 s; stop polling the moment it ends.
  useEffect(() => {
    if (!active || !recording) return;
    const id = recording.id;
    poll.current = window.setTimeout(async () => {
      try {
        const next = await backtestApi.recording(id);
        onRecording(next);
        if (next.status !== "recording") await refreshHistory(id);
      } catch (e) { setStatus(`${(e as Error).message} Rechecking…`); onRecording({ ...recording }); }
    }, 3000);
    return () => { if (poll.current) window.clearTimeout(poll.current); };
  }, [recording]);  // re-armed by each update

  const work = async (label: string, action: () => Promise<void>) => {
    onError(null); setStatus(label); setBusy(true);
    try { await action(); } catch (e) { onError((e as Error).message); setStatus((e as Error).message); }
    finally { setBusy(false); }
  };
  const clearChain = () => { setChains({}); setPicks(() => ({})); onPreview(null); };

  const chainFor = (leg: Leg) => (leg.expiry === "back" ? chains.back : chains.front);
  const contract = (name: string) => {
    const leg = legs.find((l) => l.name === name);
    return leg ? chainFor(leg)?.contracts.find((c) => c.code === picks[name]) : undefined;
  };
  const picked = Object.fromEntries(legs.map((l) => [l.name, contract(l.name)]));
  const complete = legs.every((l) => picked[l.name]);
  const label = (c: Contract) => `${c.option_type === "call" ? "Call" : "Put"} ${money(c.strike)} · ${c.code.replace(/^US\./, "")}`;

  const selection = () => {
    const base = { strategy: spec.key, structure: spec.key === "strangle" ? {} : structure, symbol: stock, expiry };
    if (spec.key === "strangle" || spec.custom_counts) {
      return { ...base, first_contract: picks[legs[0].name], second_contract: picks[legs[1].name] };
    }
    return { ...base, legs: picks, back_expiry: spec.time_spread ? backExpiry : null };
  };

  const loadChain = (which: "front" | "back", date: string) => work("Loading option contracts…", async () => {
    const c = await backtestApi.chain(stock, date);
    setChains((prev) => ({ ...prev, [which]: c }));
    setPicks((prev) => Object.fromEntries(Object.entries(prev).filter(([name]) => legs.find((l) => l.name === name)?.expiry !== which)));
    onPreview(null);
    setStatus(c.warning || `${c.contracts.length} standard contracts loaded for ${date}. Choose ${spec.time_spread ? "the legs for this expiry" : "each leg"} and refresh their quotes.`);
  });

  return (
    <div className="s-opend">
      <p className="s-hint">Uses your configured OpenD quote connection. Start OpenD and sign in on this computer.</p>
      <label htmlFor="od-query">Search US stocks</label>
      <div className="s-search-row">
        <input id="od-query" type="search" value={query} disabled={locked} placeholder="Ticker or company name" autoComplete="off"
               onChange={(e) => setQuery(e.target.value)}
               onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.currentTarget.nextSibling as HTMLButtonElement)?.click(); } }} />
        <button type="button" className="s-button s-secondary" disabled={locked} onClick={() => work("Searching US stocks…", async () => {
          const r = await backtestApi.stocks(query);
          clearChain(); setExpiries([]); setExpiry(""); setBackExpiry(""); setStockNote("");
          setStocks(r.stocks);
          const exact = r.stocks.find((s) => s.symbol === "US." + query.trim().toUpperCase().replace(/^US\./, ""));
          setStock(r.stocks.length === 1 ? r.stocks[0].symbol : exact?.symbol ?? "");
          setStatus(r.stocks.length ? "Choose a stock and load its option expiries." : "No matches. Try a ticker such as AAPL or NFLX.");
        })}>Search</button>
      </div>
      <label htmlFor="od-stock">US stock</label>
      <select id="od-stock" value={stock} disabled={locked} onChange={(e) => { setStock(e.target.value); clearChain(); setExpiries([]); }}>
        <option value="">{stocks.length ? "Select a US stock" : "Search for a stock"}</option>
        {stocks.map((s) => <option key={s.symbol} value={s.symbol}>{s.symbol.replace(/^US\./, "")} · {s.name}</option>)}
      </select>
      <button type="button" className="s-button s-secondary" disabled={locked || !stock} onClick={() => work("Loading option expiries…", async () => {
        clearChain();
        const r = await backtestApi.expiries(stock);
        setStockNote(`${r.name} · last ${money(r.spot)} · source ${r.stock_updated_at || "time unavailable"} ET`);
        setExpiries(r.expiries); setExpiry(""); setBackExpiry("");
        setStatus(r.expiries.length ? "Choose an expiry, then load its contracts." : "No option expiries were returned for this stock.");
      })}>Load expiries</button>
      {stockNote && <p className="s-hint">{stockNote}</p>}

      <label htmlFor="od-expiry">{spec.time_spread ? "Near expiry" : "Option expiry"}</label>
      <select id="od-expiry" value={expiry} disabled={locked || !expiries.length}
              onChange={(e) => { setExpiry(e.target.value); clearChain(); }}>
        <option value="">{expiries.length ? "Choose an expiry" : "Load a stock first"}</option>
        {expiries.map((d) => <option key={d} value={d}>{d}</option>)}
      </select>
      <button type="button" className="s-button s-secondary" disabled={locked || !expiry} onClick={() => loadChain("front", expiry)}>Load contracts</button>

      {spec.time_spread && (
        <>
          <label htmlFor="od-back-expiry">Later expiry</label>
          <select id="od-back-expiry" value={backExpiry} disabled={locked || !expiry}
                  onChange={(e) => { setBackExpiry(e.target.value); setChains((c) => ({ front: c.front })); onPreview(null); }}>
            <option value="">{expiry ? "Choose a later expiry" : "Choose the near expiry first"}</option>
            {expiries.filter((d) => d > expiry).map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
          <button type="button" className="s-button s-secondary" disabled={locked || !backExpiry} onClick={() => loadChain("back", backExpiry)}>
            Load later contracts</button>
        </>
      )}

      {legs.map((leg) => {
        const chain = chainFor(leg);
        const others = { ...picked, [leg.name]: undefined };
        const options = (chain?.contracts ?? []).filter((c) => fits(spec, structure, leg, c, others, chain?.spot ?? 0));
        return (
          <div key={leg.name}>
            <label htmlFor={`od-leg-${leg.name}`}>
              {/^(Buy|Sell)$/.test(leg.label) ? `${leg.label} ${leg.option_type}${leg.count > 1 ? "s" : ""}` : leg.label}
              {leg.count > 1 && <span className="s-unit">× {leg.count}</span>}
              {spec.time_spread && <span className="s-unit">{leg.expiry === "back" ? "later expiry" : "near expiry"}</span>}
            </label>
            <select id={`od-leg-${leg.name}`} value={picks[leg.name] ?? ""} disabled={locked || !chain}
                    onChange={(e) => { setPicks((p) => ({ ...p, [leg.name]: e.target.value })); onPreview(null); }}>
              <option value="">{chain ? `Choose a ${leg.option_type}` : "Load contracts first"}</option>
              {options.map((c) => <option key={c.code} value={c.code}>{label(c)}</option>)}
            </select>
          </div>
        );
      })}
      <button type="button" className="s-button s-secondary" disabled={locked || !complete} onClick={() => work("Refreshing selected quotes…", async () => {
        onPreview(await backtestApi.preview(selection()));
        setStatus("Quotes loaded. Record new observations to run a target comparison.");
      })}>Refresh selected quotes</button>
      <p className="s-hint" role="status" aria-live="polite">{status}</p>

      <details className="s-recording-controls">
        <summary>Record quotes for a comparison</summary>
        <p className="s-hint">OpenD snapshots describe the current market. Record new quotes to build a replay dataset; past bid/ask paths cannot be reconstructed from option candles.</p>
        <div className="s-field-grid">
          <div><label htmlFor="od-min">Recording window <span className="s-unit">min</span></label>
            <input id="od-min" type="number" min={1} max={390} step={1} value={minutes} disabled={locked} onChange={(e) => setMinutes(Number(e.target.value))} /></div>
          <div><label htmlFor="od-units">Position units</label>
            <input id="od-units" type="number" min={1} max={100} step={1} value={units} disabled={locked} onChange={(e) => onUnits(Number(e.target.value))} /></div>
        </div>
        {!active && (
          <button type="button" className="s-button s-secondary" disabled={locked || !complete} onClick={() => work("Starting quote recording…", async () => {
            const r = await backtestApi.start({ ...selection(), duration_minutes: minutes, quantity: units });
            onRecording(r); await refreshHistory(r.id); setStatus("Recording started. Every leg is sampled locally.");
          })}>Start quote recording</button>
        )}
        {active && recording && (
          <button type="button" className="s-button s-secondary" disabled={busy} onClick={() => work("Stopping recording…", async () => {
            const r = await backtestApi.stop(recording.id); onRecording(r); await refreshHistory(r.id);
            setStatus("Recording stopped. Its original planned exit is unchanged.");
          })}>Stop recording</button>
        )}
        <p className="s-hint">Samples about every 10 seconds during the US regular session, plus a 60-second exit retry window. Runs while the local server stays open. No orders are placed.</p>
      </details>

      <label htmlFor="od-recordings">Saved quote recordings</label>
      <select id="od-recordings" value={choice} disabled={locked} onChange={(e) => setChoice(e.target.value)}>
        <option value="">{history.length ? "Choose a quote recording" : "No recordings yet"}</option>
        {history.map((r) => <option key={r.id} value={r.id}>{r.symbol.replace(/^US\./, "")} · {r.strategy.replaceAll("_", " ")} · {r.status} · {new Date(r.created_at).toLocaleString()}</option>)}
      </select>
      <button type="button" className="s-button s-secondary" disabled={locked || !choice} onClick={() => work("Loading recorded quotes…", async () => {
        onRecording(await backtestApi.recording(choice)); setStatus("Recorded quotes selected. You can now compare profit targets.");
      })}>Use selected recording</button>
      {recording && (
        <>
          <p className="s-hint" role="status">
            Recording: {recording.symbol.replace(/^US\./, "")} · {recording.contracts.map((c) => c.code.replace(/^US\./, "")).join(", ")} ·
            {" "}{recording.status} · {recording.samples} samples / {recording.quote_rows} quote rows.
            {" "}Planned final exit {new Date(recording.planned_exit_at).toLocaleString()}.
            {recording.quality_issues ? ` ${recording.quality_issues} quote quality issues.` : ""} {recording.error ?? ""}
          </p>
          <div className="s-recording-downloads">
            {(["quotes", "entries", "sessions"] as const).map((n) => (
              <a key={n} href={backtestApi.recordingFile(recording.id, n)} download>{n[0].toUpperCase() + n.slice(1)} CSV</a>))}
          </div>
        </>
      )}
    </div>
  );
}

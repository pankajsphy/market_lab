import { useEffect, useRef, useState } from "react";
import { Callout, DataTable, QuietNote } from "../../components/ui/primitives";
import {
  backtestApi, isSpread, money, type Chain, type Contract, type Preview, type Recording, type Strategy, type Structure,
} from "./api";

// Read-only OpenD: find a stock, pick two contracts that fit the strategy,
// look at their quotes, and record ~10-second snapshots to replay later.
// Nothing here places an order. Past bid/ask paths cannot be rebuilt from
// option candles, which is why a comparison needs a recording at all.

const decimal = (n: number | null | undefined) => (n == null ? "—" : Number(n).toLocaleString("en-US", { maximumFractionDigits: 4 }));

export default function OpenDPanel({ strategy, structure, fee, slippage, disabled, recording, onRecording, onError }: {
  strategy: Strategy; structure: Structure; fee: number; slippage: number; disabled: boolean;
  recording: Recording | null; onRecording: (r: Recording | null) => void; onError: (m: string | null) => void;
}) {
  const spread = isSpread(strategy);
  const [query, setQuery] = useState("AAPL");
  const [stocks, setStocks] = useState<{ symbol: string; name: string }[]>([]);
  const [stock, setStock] = useState("");
  const [stockNote, setStockNote] = useState("");
  const [expiries, setExpiries] = useState<string[]>([]);
  const [expiry, setExpiry] = useState("");
  const [chain, setChain] = useState<Chain | null>(null);
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [minutes, setMinutes] = useState(5);
  const [units, setUnits] = useState(1);
  const [history, setHistory] = useState<Recording[]>([]);
  const [choice, setChoice] = useState("");
  const [status, setStatus] = useState("Search a stock, choose an expiry, then select the two contracts.");
  const [busy, setBusy] = useState(false);
  const poll = useRef<number | null>(null);

  const active = recording?.status === "recording";
  const locked = disabled || busy || active;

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
  const clearChain = () => { setChain(null); setFirst(""); setSecond(""); setPreview(null); if (!active) onRecording(null); };

  // Which contracts fit: a strangle buys an OTM call and an OTM put; a spread
  // uses one option type, with the long strike on the side the strategy needs.
  const candidates = chain?.contracts ?? [];
  const firstList = candidates.filter((c) => (spread ? c.option_type === structure.option_type : c.option_type === "call" && c.strike > (chain?.spot ?? 0)));
  const firstContract = candidates.find((c) => c.code === first);
  const longLower = (structure.option_type === "call") === (strategy === "ratio_spread");
  const secondList = candidates.filter((c) => (spread
    ? c.option_type === structure.option_type && c.code !== first && (!firstContract || (longLower ? c.strike > firstContract.strike : c.strike < firstContract.strike))
    : c.option_type === "put" && c.strike < (chain?.spot ?? 0)));
  const label = (c: Contract) => `${c.option_type === "call" ? "Call" : "Put"} ${money(c.strike)} · ${c.code.replace(/^US\./, "")}`;
  const selection = () => ({
    strategy, structure: spread ? structure : {}, symbol: stock, expiry, first_contract: first, second_contract: second,
  });

  const estimate = (() => {
    if (!preview) return null;
    const [a, b] = preview.quotes;
    const buys = spread ? structure.long_count : 1, sells = spread ? structure.short_count : 1;
    const otherPrice = spread ? b.bid : b.ask;
    if (a.ask == null || otherPrice == null) return "Entry cost unavailable: one or more required quotes are missing.";
    const amount = units * 100 * (buys * (a.ask + slippage) + (spread ? -sells * (otherPrice - slippage) : otherPrice + slippage))
      + (buys + sells) * fee * units;
    return `Indicative entry ${amount >= 0 ? "debit" : "credit"}: ${money(Math.abs(amount))} for ${units} unit${units === 1 ? "" : "s"}, including entry fees and slippage. A snapshot estimate, not an execution.`;
  })();

  return (
    <div className="form-grid">
      <QuietNote>Uses the configured OpenD quote connection. Start OpenD and sign in on this computer.</QuietNote>
      <div className="form-field">
        <label htmlFor="od-query">Search US stocks</label>
        <div className="button-row">
          <input id="od-query" className="input" type="search" value={query} disabled={locked} placeholder="Ticker or company name"
                 onChange={(e) => setQuery(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.currentTarget.nextSibling as HTMLButtonElement)?.click(); } }} />
          <button type="button" className="btn small" disabled={locked} onClick={() => work("Searching US stocks…", async () => {
            const r = await backtestApi.stocks(query);
            clearChain(); setExpiries([]); setExpiry(""); setStockNote("");
            setStocks(r.stocks);
            const exact = r.stocks.find((s) => s.symbol === "US." + query.trim().toUpperCase().replace(/^US\./, ""));
            setStock(r.stocks.length === 1 ? r.stocks[0].symbol : exact?.symbol ?? "");
            setStatus(r.stocks.length ? "Choose a stock and load its option expiries." : "No matches. Try a ticker such as AAPL or NFLX.");
          })}>Search</button>
        </div>
      </div>
      <div className="form-field">
        <label htmlFor="od-stock">US stock</label>
        <div className="button-row">
          <select id="od-stock" className="input" value={stock} disabled={locked} onChange={(e) => { setStock(e.target.value); clearChain(); setExpiries([]); }}>
            <option value="">{stocks.length ? "Select a US stock" : "Search for a stock"}</option>
            {stocks.map((s) => <option key={s.symbol} value={s.symbol}>{s.symbol.replace(/^US\./, "")} · {s.name}</option>)}
          </select>
          <button type="button" className="btn small" disabled={locked || !stock} onClick={() => work("Loading option expiries…", async () => {
            clearChain();
            const r = await backtestApi.expiries(stock);
            setStockNote(`${r.name} · last ${money(r.spot)} · source ${r.stock_updated_at ?? "time unavailable"} ET`);
            setExpiries(r.expiries); setExpiry("");
            setStatus(r.expiries.length ? "Choose an expiry, then load its contracts." : "No option expiries were returned for this stock.");
          })}>Load expiries</button>
        </div>
        {stockNote && <QuietNote>{stockNote}</QuietNote>}
      </div>
      <div className="form-field">
        <label htmlFor="od-expiry">Option expiry</label>
        <div className="button-row">
          <select id="od-expiry" className="input" value={expiry} disabled={locked || !expiries.length} onChange={(e) => { setExpiry(e.target.value); clearChain(); }}>
            <option value="">{expiries.length ? "Choose an expiry" : "Load a stock first"}</option>
            {expiries.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
          <button type="button" className="btn small" disabled={locked || !expiry} onClick={() => work("Loading option contracts…", async () => {
            clearChain();
            const c = await backtestApi.chain(stock, expiry);
            setChain(c);
            setStatus(c.warning ?? `${c.contracts.length} standard contracts loaded. Choose both legs and refresh their quotes.`);
          })}>Load contracts</button>
        </div>
      </div>
      <div className="form-row">
        <div className="form-field">
          <label htmlFor="od-first">{spread ? "Long contract · buy" : "Call contract · buy"}</label>
          <select id="od-first" className="input" value={first} disabled={locked || !chain} onChange={(e) => { setFirst(e.target.value); setSecond(""); setPreview(null); }}>
            <option value="">{chain ? "Choose first contract" : "Load contracts first"}</option>
            {firstList.map((c) => <option key={c.code} value={c.code}>{label(c)}</option>)}
          </select>
        </div>
        <div className="form-field">
          <label htmlFor="od-second">{spread ? "Short contract · sell" : "Put contract · buy"}</label>
          <select id="od-second" className="input" value={second} disabled={locked || !chain} onChange={(e) => { setSecond(e.target.value); setPreview(null); }}>
            <option value="">{chain ? "Choose second contract" : "Load contracts first"}</option>
            {secondList.map((c) => <option key={c.code} value={c.code}>{label(c)}</option>)}
          </select>
        </div>
      </div>
      <div className="button-row">
        <button type="button" className="btn small" disabled={locked || !first || !second} onClick={() => work("Refreshing selected quotes…", async () => {
          setPreview(await backtestApi.preview(selection()));
          setStatus("Quotes loaded. Record new observations to run a target comparison.");
        })}>Refresh selected quotes</button>
      </div>
      <p className="hint" role="status" aria-live="polite">{status}</p>

      {preview && (
        <div className="stack-tight">
          <span className="form-field-label">{preview.symbol.replace(/^US\./, "")} · {preview.expiry} expiry · stock {money(preview.spot)} · {new Date(preview.observed_at).toLocaleString()}</span>
          <DataTable label="Selected contract quotes">
            <thead><tr><th>Leg</th><th className="num">Bid</th><th className="num">Ask</th><th className="num">Size</th><th className="num">IV</th>
              <th className="num">Delta</th><th className="num">Theta</th><th className="num">OI</th></tr></thead>
            <tbody>{preview.quotes.map((q, i) => {
              const c = preview.contracts[i];
              return (
                <tr key={q.contract}>
                  <td><span className="cell-main">{spread ? (i === 0 ? "Buy" : "Sell") : "Buy"} {c.option_type} {money(c.strike)}</span>
                    <span className="cell-sub">{q.source_update_time ?? "No source time"}{q.quality_issue ? ` · ${q.quality_issue.replaceAll("_", " ")}` : ""}</span></td>
                  <td className="num">{money(q.bid)}</td><td className="num">{money(q.ask)}</td>
                  <td className="num">{decimal(q.bid_size)} / {decimal(q.ask_size)}</td>
                  <td className="num">{q.iv_percent == null ? "—" : `${decimal(q.iv_percent)}%`}</td>
                  <td className="num">{decimal(q.delta)}</td><td className="num">{decimal(q.theta)}</td><td className="num">{decimal(q.open_interest)}</td>
                </tr>
              );
            })}</tbody>
          </DataTable>
          {estimate && <Callout tone="info">{estimate}</Callout>}
        </div>
      )}

      <details className="evidence">
        <summary>Record quotes for a comparison</summary>
        <div className="form-grid" style={{ marginTop: 10 }}>
          <QuietNote>Samples about every 10 seconds during the US regular session, plus a 60-second exit retry window, while the backend runs. No orders are placed.</QuietNote>
          <div className="form-row">
            <div className="form-field"><label htmlFor="od-min">Recording window (min)</label>
              <input id="od-min" type="number" min={1} max={390} value={minutes} disabled={locked} onChange={(e) => setMinutes(Number(e.target.value))} /></div>
            <div className="form-field"><label htmlFor="od-units">Position units</label>
              <input id="od-units" type="number" min={1} value={units} disabled={locked} onChange={(e) => setUnits(Number(e.target.value))} /></div>
          </div>
          <div className="button-row">
            <button type="button" className="btn small" disabled={locked || !first || !second} onClick={() => work("Starting quote recording…", async () => {
              const r = await backtestApi.start({ ...selection(), duration_minutes: minutes, quantity: units });
              onRecording(r); await refreshHistory(r.id); setStatus("Recording started. Both contracts are sampled locally.");
            })}>Start quote recording</button>
            {active && recording && (
              <button type="button" className="btn small" disabled={busy} onClick={() => work("Stopping recording…", async () => {
                const r = await backtestApi.stop(recording.id); onRecording(r); await refreshHistory(r.id);
                setStatus("Recording stopped. Its original planned exit is unchanged.");
              })}>Stop recording</button>
            )}
          </div>
        </div>
      </details>

      <div className="form-field">
        <label htmlFor="od-recordings">Saved quote recordings</label>
        <div className="button-row">
          <select id="od-recordings" className="input" value={choice} disabled={locked} onChange={(e) => setChoice(e.target.value)}>
            <option value="">{history.length ? "Choose a quote recording" : "No recordings yet"}</option>
            {history.map((r) => <option key={r.id} value={r.id}>{r.symbol.replace(/^US\./, "")} · {r.strategy.replaceAll("_", " ")} · {r.status} · {new Date(r.created_at).toLocaleString()}</option>)}
          </select>
          <button type="button" className="btn small" disabled={locked || !choice} onClick={() => work("Loading recorded quotes…", async () => {
            onRecording(await backtestApi.recording(choice)); setStatus("Recorded quotes selected. You can now compare profit targets.");
          })}>Use recording</button>
        </div>
      </div>
      {recording && (
        <div className="stack-tight">
          <p className="hint" role="status">
            {recording.symbol.replace(/^US\./, "")} · {recording.status} · {recording.samples} samples / {recording.quote_rows} quote rows.
            {" "}Planned final exit {new Date(recording.planned_exit_at).toLocaleString()}.
            {recording.quality_issues ? ` ${recording.quality_issues} quote quality issues.` : ""} {recording.error ?? ""}
          </p>
          <div className="button-row">
            {(["quotes", "entries", "sessions"] as const).map((n) => (
              <a key={n} className="btn small" href={backtestApi.recordingFile(recording.id, n)} download>{n} CSV</a>))}
          </div>
        </div>
      )}
    </div>
  );
}

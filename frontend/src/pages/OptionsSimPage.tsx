import { useCallback, useEffect, useMemo, useState } from "react";
import Plot from "react-plotly.js";
import {
  evaluatePosition,
  fetchOptionChain,
  fetchOptionExpirations,
  fetchSimCatalog,
} from "../api";
import SymbolInput from "../components/SymbolInput";
import Term from "../components/Term";
import type { OptionContract, SimCatalog, SimEvaluation } from "../types";
import { useDebounced } from "../useDebounced";
import { useDocumentTitle } from "../useDocumentTitle";

// Build a position from real strikes and see what it pays at expiry.
//
// **Everything on this page is model-free.** Payoff at expiry is intrinsic
// value minus what you paid — exact arithmetic with no volatility assumption,
// no interest rate and no distribution. That is why there is no "probability"
// number here yet: it would need a model, and the honest version of this page
// is the half that cannot be wrong for modelling reasons.
//
// Legs are added by clicking chain rows, never by typing a strike. A typed
// strike can be one that is not listed, at an expiry the contract does not
// have, at a price nobody is quoting.

function money(v: number | null | undefined): string {
  if (v === null || v === undefined) return "--";
  return `${v < 0 ? "-" : ""}$${Math.abs(v).toFixed(2)}`;
}

function num(v: number | null | undefined, d = 2): string {
  return v === null || v === undefined ? "--" : v.toFixed(d);
}

interface Chosen {
  code: string;
  quantity: number;
  describes: string;
}

export default function OptionsSimPage() {
  const [ticker, setTicker] = useState("");
  const symbol = useDebounced(ticker.trim().toUpperCase(), 400);
  useDocumentTitle(symbol ? `${symbol} simulator` : "Options simulator");

  const [catalog, setCatalog] = useState<SimCatalog | null>(null);
  const [expiries, setExpiries] = useState<string[]>([]);
  const [expiry, setExpiry] = useState("");
  const [rows, setRows] = useState<OptionContract[]>([]);
  const [chosen, setChosen] = useState<Chosen[]>([]);
  const [basis, setBasis] = useState("mid");
  const [result, setResult] = useState<SimEvaluation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchSimCatalog().then(setCatalog).catch(() => setCatalog(null));
  }, []);

  useEffect(() => {
    if (!symbol) return;
    setChosen([]);
    setResult(null);
    setExpiry("");
    setRows([]);
    fetchOptionExpirations(symbol)
      .then((d) => setExpiries(d.expirations ?? []))
      .catch((e) => setError((e as Error).message));
  }, [symbol]);

  useEffect(() => {
    if (!symbol || !expiry) return;
    fetchOptionChain(symbol, expiry)
      .then((d) => setRows(d.contracts ?? []))
      .catch((e) => setError((e as Error).message));
  }, [symbol, expiry]);

  const add = (row: OptionContract, quantity: number) => {
    setChosen((prev) => {
      const at = prev.findIndex((c) => c.code === row.code);
      const describes = `${row.option_type} ${num(row.option_strike_price)}`;
      if (at < 0) return [...prev, { code: row.code, quantity, describes }];
      const next = [...prev];
      const merged = next[at].quantity + quantity;
      // Netting to zero removes the leg rather than leaving a no-op that
      // still costs a row in the request.
      if (merged === 0) return next.filter((_, i) => i !== at);
      next[at] = { ...next[at], quantity: merged };
      return next;
    });
  };

  const run = useCallback(async () => {
    if (!symbol || !expiry || chosen.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await evaluatePosition({
        symbol, expiry, price_basis: basis,
        legs: chosen.map((c) => ({ code: c.code, quantity: c.quantity })),
      }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }, [symbol, expiry, chosen, basis]);

  // Re-evaluate whenever the position or the price basis changes: it is one
  // cheap call and a stale curve beside a changed position is worse than none.
  useEffect(() => {
    if (chosen.length) void run();
    else setResult(null);
  }, [chosen, basis, run]);

  const traces = useMemo(() => {
    if (!result?.prices || !result.expiry_pnl) return [];
    return [{
      x: result.prices, y: result.expiry_pnl, type: "scatter" as const,
      mode: "lines" as const, name: "P&L at expiry",
      line: { color: "#2962ff", width: 2 },
    }];
  }, [result]);

  const shapes = useMemo(() => {
    if (!result?.prices) return [];
    const out: Record<string, unknown>[] = [
      { type: "line", xref: "paper", x0: 0, x1: 1, y0: 0, y1: 0,
        line: { color: "#888", width: 1, dash: "dot" } },
    ];
    if (result.spot) {
      out.push({ type: "line", yref: "paper", y0: 0, y1: 1,
        x0: result.spot, x1: result.spot,
        line: { color: "#b8860b", width: 1.5 } });
    }
    for (const b of result.breakevens ?? []) {
      out.push({ type: "line", yref: "paper", y0: 0, y1: 1, x0: b, x1: b,
        line: { color: "#089981", width: 1, dash: "dash" } });
    }
    return out;
  }, [result]);

  return (
    <div className="options-page">
      <div className="options-head">
        <SymbolInput value={ticker} onChange={setTicker} placeholder="Symbol (e.g. NFLX)" />
        {expiries.length > 0 && (
          <select value={expiry} onChange={(e) => setExpiry(e.target.value)}>
            <option value="">Pick an expiry…</option>
            {expiries.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        )}
        {catalog && (
          <label className="hint">
            price{" "}
            <select value={basis} onChange={(e) => setBasis(e.target.value)}>
              {catalog.price_bases.map((b) => <option key={b} value={b}>{b}</option>)}
            </select>
          </label>
        )}
        {busy && <span className="hint">evaluating…</span>}
      </div>

      {error && <p className="error">{error}</p>}
      {result && !result.covered && <p className="hint">{result.detail}</p>}

      {catalog && (
        <p className="hint">{catalog.notes.model}. {catalog.notes.price_basis}.</p>
      )}

      {chosen.length > 0 && (
        <section className="options-section">
          <div className="options-head">
            <span className="panel-title">Position</span>
            <button type="button" onClick={() => setChosen([])}>Clear</button>
          </div>
          <div className="sim-legs">
            {chosen.map((c) => (
              <span key={c.code} className="sim-leg">
                {c.quantity > 0 ? "+" : ""}{c.quantity} {c.describes}
                <button type="button" onClick={() => add({ code: c.code } as OptionContract, -c.quantity)}>
                  ✕
                </button>
              </span>
            ))}
          </div>
        </section>
      )}

      {result?.prices && (
        <section className="options-section">
          <div className="metric-grid">
            <Stat label="Net cost" value={money(result.net_cost)}
                  hint="What opening the position costs. Negative is a credit — you were paid." />
            <Stat label="Max gain"
                  value={result.unbounded_up ? "unbounded" : money(result.max_gain)}
                  hint="The best outcome at expiry. 'Unbounded' is the honest answer for a long call — any number would just be where the chart stopped." />
            <Stat label="Max loss"
                  value={result.max_loss === null ? "unbounded" : money(result.max_loss)}
                  hint="The worst outcome at expiry. Bounded for anything with no naked short call, because a share price cannot go below zero." />
            <Stat label="Breakeven"
                  value={(result.breakevens ?? []).map((b) => num(b)).join(", ") || "--"}
                  hint="Where the position exactly breaks even at expiry. Solved exactly from the strikes, not read off the curve." />
            <Stat label="Net delta" value={num(result.greeks?.delta as number, 1)}
                  hint="How much underlying this behaves like, in shares." />
            <Stat label="Theta/day" value={money(result.greeks?.theta as number)}
                  hint="What the position loses to time decay in a day, at the current rate." />
          </div>

          <Plot
            data={traces}
            layout={{
              autosize: true, height: 420, margin: { l: 56, r: 24, t: 16, b: 40 },
              xaxis: { title: { text: `${symbol} at expiry ${result.expiry}` } },
              yaxis: { title: { text: "profit / loss" } },
              shapes: shapes as never, showlegend: false,
              paper_bgcolor: "transparent", plot_bgcolor: "transparent",
            }}
            config={{ displayModeBar: false, responsive: true }}
            style={{ width: "100%" }}
          />
          <p className="hint">
            Gold line is spot, dashed green the breakeven. {result.assumptions?.note}
          </p>
          {(result.warnings ?? []).map((w) => (
            <p className="hint" key={w}>⚠ {w}</p>
          ))}
        </section>
      )}

      {rows.length > 0 && (
        <section className="options-section">
          <span className="panel-title">{symbol} {expiry} — click to add a leg</span>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Type</th><th>Strike</th><th>Bid</th><th>Ask</th>
                  <th><Term hint="Implied volatility, annualised.">IV</Term></th>
                  <th><Term hint="Price move per $1 of underlying.">Delta</Term></th>
                  <th>OI</th><th>Vol</th><th>Add</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.code}>
                    <td>{r.option_type}</td>
                    <td>{num(r.option_strike_price)}</td>
                    <td>{num((r as unknown as { bid_price: number }).bid_price)}</td>
                    <td>{num((r as unknown as { ask_price: number }).ask_price)}</td>
                    <td>{num(r.option_implied_volatility, 1)}</td>
                    <td>{num(r.option_delta, 3)}</td>
                    <td>{r.option_open_interest ?? "--"}</td>
                    <td>{r.volume ?? "--"}</td>
                    <td>
                      <button type="button" onClick={() => add(r, 1)}>buy</button>{" "}
                      <button type="button" onClick={() => add(r, -1)}>sell</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="metric">
      <span className="metric-label"><Term hint={hint}>{label}</Term></span>
      <span className="metric-value">{value}</span>
    </div>
  );
}

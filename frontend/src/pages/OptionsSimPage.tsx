import { useCallback, useEffect, useMemo, useState } from "react";
import { themedLayout } from "../chartTheme";
import { useTheme } from "../useTheme";
import Plot from "react-plotly.js";
import {
  evaluatePosition,
  fetchOptionChain,
  openPaperPosition,
  fetchOptionExpirations,
  fetchSimCatalog,
} from "../api";
import ArchiveHealth from "../components/ArchiveHealth";
import PaperPositions from "../components/PaperPositions";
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
  const { resolved: theme } = useTheme();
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
  const [paperKey, setPaperKey] = useState(0);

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
    const out = [{
      x: result.prices, y: result.expiry_pnl, type: "scatter" as const,
      mode: "lines" as const, name: "at expiry",
      line: { color: "#2962ff", width: 2 },
    }];
    // The before-expiry curve is absent, not zero, when a leg has no vol.
    if (result.target_pnl) {
      out.push({
        x: result.prices, y: result.target_pnl, type: "scatter" as const,
        mode: "lines" as const, name: `in ${result.target_days}d`,
        line: { color: "#b8860b", width: 1.5, dash: "dot" } as never,
      });
    }
    return out;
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
            {/* Records it at today's real quotes, so it is evidence later
                rather than a remembered intention. */}
            <button
              type="button"
              disabled={busy || !expiry}
              onClick={() => {
                void openPaperPosition({
                  name: `${symbol} ${chosen.map((c) => `${c.quantity > 0 ? "+" : ""}${c.quantity} ${c.describes}`).join(" / ")}`,
                  symbol, expiry, price_basis: basis,
                  legs: chosen.map((c) => ({ code: c.code, quantity: c.quantity })),
                }).then(() => setPaperKey((k) => k + 1))
                  .catch((e) => setError((e as Error).message));
              }}
            >
              Paper-trade it
            </button>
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
            layout={themedLayout({
              autosize: true, height: 420, margin: { l: 56, r: 24, t: 16, b: 40 },
              xaxis: { title: { text: `${symbol} at expiry ${result.expiry}` } },
              yaxis: { title: { text: "profit / loss" } },
              shapes: shapes as never, showlegend: true,
              legend: { orientation: "h", y: -0.18 },
            }, theme)}
            config={{ displayModeBar: false, responsive: true }}
            style={{ width: "100%" }}
          />
          <p className="hint">
            Solid line is P&amp;L at expiry; dotted is what it would be worth
            {result.target_days ? ` in ${result.target_days} days` : " earlier"}.
            Vertical gold is spot, dashed green the breakeven.
          </p>

          {result.outlook && (
            <div className="sim-outlook">
              <div>
                <Term hint="Under the risk-neutral measure — what the market's own pricing implies about the outcome. This is NOT a forecast: under this measure a stock's expected return is the risk-free rate, which nobody believes as a prediction. It is the measure options are priced under, which makes it right for asking what a price implies and wrong for asking what will happen.">
                  Market-implied chance of profit
                </Term>
                <strong> {(result.outlook.chance_of_profit * 100).toFixed(1)}%</strong>
                <span className="hint"> at {(result.outlook.sigma * 100).toFixed(1)}% vol ({result.outlook.sigma_source})</span>
              </div>
              <div className="hint">
                {/* The spread, not just the number: implied and realised vol
                    disagree by enough to move this several points, and one
                    figure to two decimals hides that. */}
                Under other defensible volatilities:{" "}
                {Object.entries(result.outlook.alternatives)
                  .map(([k, v]) => `${k} ${(v * 100).toFixed(1)}%`)
                  .join(" · ")}
                . The spread is the honest answer — pick a different vol and
                the number moves.
              </div>
              <div className="hint">
                Expected P&amp;L {money(result.outlook.expected_pnl)} under the same measure.
              </div>
            </div>
          )}

          {result.assumptions && (
            <div className="sim-assumptions">
              <strong>Assumptions</strong>
              <span>rate {((result.assumptions.rate as number) * 100).toFixed(2)}% — {result.assumptions.rate_source}</span>
              <span>dividends — {result.assumptions.dividend_source}</span>
              <span>volatility — {result.assumptions.volatility}</span>
              <span>{result.assumptions.model}</span>
              <span>Payoff at expiry itself is {result.assumptions.expiry_curve}.</span>
            </div>
          )}
          {(result.warnings ?? []).map((w) => (
            <p className="hint" key={w}>⚠ {w}</p>
          ))}
        </section>
      )}

      <PaperPositions refreshKey={paperKey} />

      <ArchiveHealth onRefreshed={() => setPaperKey((k) => k + 1)} />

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

import { useCallback, useEffect, useState } from "react";
import {
  fetchOptionChain,
  fetchOptionExpirations,
  fetchOptionPositions,
  fetchOptionVolatility,
  fetchUnusualOptions,
} from "../api";
import SymbolInput from "../components/SymbolInput";
import Term from "../components/Term";
import VolHistory from "../components/VolHistory";
import type {
  OptionContract,
  OptionPosition,
  OptionVolatility,
  UnusualOptionEvent,
} from "../types";
import { useDebounced } from "../useDebounced";
import { useDocumentTitle } from "../useDocumentTitle";

// Options, in four views ordered by how often each decides anything.
//
// US and HK only. This account's gateway has no AU options feed at all, so an
// ASX symbol says so plainly rather than showing empty rows -- the same
// `covered: false` contract the shorts panel uses.
//
// Nothing here is cached. Greeks go stale in seconds, and a cached delta is
// worse than no delta because it looks current.

function num(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined ? "--" : value.toFixed(digits);
}

function money(value: number | null | undefined): string {
  return value === null || value === undefined ? "--" : `$${value.toFixed(2)}`;
}

function signed(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "--";
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}`;
}

function tone(value: number | null | undefined): string {
  if (value === null || value === undefined) return "";
  return value > 0 ? "gain-positive" : value < 0 ? "gain-negative" : "";
}

// ------------------------------------------------------------- positions
function Positions() {
  const [rows, setRows] = useState<OptionPosition[]>([]);
  const [detail, setDetail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchOptionPositions()
      .then((d) => {
        setRows(d.positions);
        setDetail(d.detail ?? null);
      })
      .catch((e) => setError((e as Error).message));
  }, []);

  if (error) return <p className="error">{error}</p>;
  if (detail && rows.length === 0) return <p className="hint">{detail}</p>;
  if (rows.length === 0) return null;

  // Book-level totals. Theta is the one worth leading with: it is what the
  // whole position costs to hold for another day, and no single row shows it.
  const theta = rows.reduce((sum, r) => sum + (r.theta_per_day ?? 0), 0);
  const deltaExposure = rows.reduce((sum, r) => sum + (r.delta_exposure ?? 0), 0);
  const disagreeing = rows.filter((r) => r.multiplier_disagrees);

  return (
    <section className="options-section">
      <div className="options-head">
        <span className="panel-title">Open positions</span>
        <span className="hint">
          <Term hint="Delta x contracts x 100, summed. How much underlying stock this book behaves like right now -- the premium paid never shows it.">
            net delta exposure
          </Term>{" "}
          <strong className={tone(deltaExposure)}>{signed(deltaExposure, 0)}</strong> shares ·{" "}
          <Term hint="What the whole book loses to time decay in one day, in dollars, if nothing else moves. Options are a wasting asset and this is the rate.">
            theta
          </Term>{" "}
          <strong className={tone(theta)}>{signed(theta, 2)}</strong>/day
        </span>
      </div>

      {disagreeing.length > 0 && (
        <p className="error">
          {disagreeing.map((r) => r.ticker).join(", ")}: the broker reports a contract
          multiplier of {disagreeing[0].multiplier_reported}, not the{" "}
          {disagreeing[0].multiplier_assumed} the ledger assumes. Every cost and value
          figure for {disagreeing.length > 1 ? "these positions" : "this position"} is
          wrong until that is reconciled.
        </p>
      )}

      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              <th>Contract</th>
              <th>Qty</th>
              <th>Last</th>
              <th>Cost</th>
              <th>Value</th>
              <th><Term hint="Implied volatility: what the option's price says about expected movement, annualised.">IV</Term></th>
              <th><Term hint="How much the option price moves per $1 of underlying. Negative for puts. Also read as a rough probability of finishing in the money.">Delta</Term></th>
              <th><Term hint="How fast delta itself changes as the underlying moves. High gamma means the position's direction flips quickly near the strike.">Gamma</Term></th>
              <th><Term hint="Dollars lost per day to time decay for this position, at the current rate.">Theta/day</Term></th>
              <th><Term hint="Calendar days until expiry.">DTE</Term></th>
              <th><Term hint="Whether the next earnings report lands before this contract expires. An option that expires first never sees the move it is partly priced in anticipation of.">Earnings</Term></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.code}>
                <td>
                  {r.describes}
                  <span className="hint"> {r.owner}</span>
                </td>
                <td>{r.contracts}</td>
                <td>{money(r.last_price)}</td>
                <td>{money(r.total_cost)}</td>
                <td>{money(r.market_value)}</td>
                <td>{num(r.option_implied_volatility, 1)}</td>
                <td className={tone(r.option_delta)}>{num(r.option_delta, 3)}</td>
                <td>{num(r.option_gamma, 4)}</td>
                <td className={tone(r.theta_per_day)}>{signed(r.theta_per_day, 2)}</td>
                <td>{r.option_expiry_date_distance ?? "--"}</td>
                <td>
                  {r.earnings ? (
                    <>
                      {r.earnings.date}
                      <span className={r.earnings_before_expiry ? "" : "hint"}>
                        {r.earnings_before_expiry
                          ? ` · before expiry${r.earnings.pub_type === "AFTER" ? " (after close)" : ""}`
                          : " · after this expires"}
                      </span>
                    </>
                  ) : (
                    <span className="hint">none scheduled</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// ------------------------------------------------------------ volatility
function Volatility({ symbol }: { symbol: string }) {
  const [data, setData] = useState<OptionVolatility | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!symbol) return;
    setError(null);
    fetchOptionVolatility(symbol)
      .then(setData)
      .catch((e) => setError((e as Error).message));
  }, [symbol]);

  if (!symbol) return null;
  if (error) return <p className="error">{error}</p>;
  if (!data) return null;
  if (!data.covered) return <p className="hint">{data.detail}</p>;
  if (data.listed === false) return <p className="hint">{data.detail}</p>;

  const spread = data.iv_minus_hv30;

  return (
    <section className="options-section">
      <span className="panel-title">{symbol} volatility</span>
      {data.earnings && (
        <p className="hint">
          Next report {data.earnings.date}
          {data.earnings.days_away !== null && ` — ${data.earnings.days_away} days away`}
          {data.earnings.pub_type === "AFTER"
            ? ", after the close (the following session reacts)"
            : data.earnings.pub_type === "BEFORE"
              ? ", before the open (that morning reacts)"
              : ""}
          . Implied volatility is usually bid into a report and falls after it,
          so a high IV rank this close to one is often the event, not a view.
        </p>
      )}
      <div className="metric-grid">
        <Metric label="IV" value={`${num(data.iv, 1)}%`}
                hint="Implied volatility: the annualised move the option market is charging for." />
        <Metric label="IV rank" value={num(data.iv_rank, 0)}
                hint="Where IV sits between its 52-week low and high, 0-100. Says how extended the level is within the range." />
        <Metric label="IV percentile" value={num(data.iv_percentile, 0)}
                hint="The share of days in the last year when IV was LOWER. A different question from rank -- a skewed year separates them, and they are routinely swapped." />
        <Metric label="30d realised" value={`${num(data.hv_30d, 1)}%`}
                hint="What the stock has actually done over the last 30 days, annualised." />
        <Metric label="IV − realised" value={signed(spread, 1)} tone={spread}
                hint="What the option market charges over what the stock has actually been doing. Positive means premium is expensive relative to recent movement." />
        <Metric label="Put/call volume" value={num(data.put_call_volume_ratio, 2)}
                hint="Today's positioning. Above 1 means more puts than calls traded." />
        <Metric label="Put/call OI" value={num(data.put_call_oi_ratio, 2)}
                hint="The standing book rather than today's flow. High in both this and volume is a position that has been building; high in volume alone is a day of hedging." />
      </div>
    </section>
  );
}

function Metric({ label, value, hint, tone: t }: {
  label: string; value: string; hint?: string; tone?: number | null;
}) {
  return (
    <div className="metric">
      <span className="metric-label"><Term hint={hint}>{label}</Term></span>
      <span className={`metric-value ${tone(t)}`}>{value}</span>
    </div>
  );
}

// ----------------------------------------------------------------- chain
function Chain({ symbol }: { symbol: string }) {
  const [expiries, setExpiries] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string>("");
  const [rows, setRows] = useState<OptionContract[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!symbol) return;
    setRows([]);
    setChosen("");
    fetchOptionExpirations(symbol)
      .then((d) => setExpiries(d.expirations ?? []))
      .catch((e) => setError((e as Error).message));
  }, [symbol]);

  const load = useCallback(
    async (expiry: string) => {
      setBusy(true);
      setError(null);
      try {
        const d = await fetchOptionChain(symbol, expiry);
        setRows(d.contracts ?? []);
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setBusy(false);
      }
    },
    [symbol],
  );

  if (!symbol || expiries.length === 0) return null;

  const calls = rows.filter((r) => r.option_type === "CALL");
  const puts = rows.filter((r) => r.option_type === "PUT");

  return (
    <section className="options-section">
      <div className="options-head">
        <span className="panel-title">{symbol} chain</span>
        {/* One expiry at a time: this name lists {expiries.length} of them and
            walking every one is a great deal of traffic for rows nobody reads. */}
        <select
          value={chosen}
          onChange={(e) => {
            setChosen(e.target.value);
            if (e.target.value) void load(e.target.value);
          }}
        >
          <option value="">Pick an expiry…</option>
          {expiries.map((d) => (
            <option key={d} value={d}>{d}</option>
          ))}
        </select>
        {busy && <span className="hint">loading…</span>}
      </div>

      {error && <p className="error">{error}</p>}

      {rows.length > 0 && (
        <>
          <p className="hint">
            {calls.length} calls, {puts.length} puts. A strike with no bid shows IV and
            Greeks of zero — that is an untraded contract, not a free option.
          </p>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Type</th><th>Strike</th><th>Last</th>
                  <th><Term hint="Implied volatility, annualised.">IV</Term></th>
                  <th><Term hint="Price move per $1 of underlying; roughly the chance of finishing in the money.">Delta</Term></th>
                  <th><Term hint="Rate of change of delta.">Gamma</Term></th>
                  <th><Term hint="Price move per point of implied volatility.">Vega</Term></th>
                  <th><Term hint="Price lost per day to time decay, per contract.">Theta</Term></th>
                  <th><Term hint="Contracts outstanding at this strike -- the standing book.">OI</Term></th>
                  <th>Vol</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.code}>
                    <td>{r.option_type}</td>
                    <td>{num(r.option_strike_price, 2)}</td>
                    <td>{money(r.last_price)}</td>
                    <td>{num(r.option_implied_volatility, 1)}</td>
                    <td className={tone(r.option_delta)}>{num(r.option_delta, 3)}</td>
                    <td>{num(r.option_gamma, 4)}</td>
                    <td>{num(r.option_vega, 4)}</td>
                    <td className={tone(r.option_theta)}>{num(r.option_theta, 4)}</td>
                    <td>{r.option_open_interest ?? "--"}</td>
                    <td>{r.volume ?? "--"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

// -------------------------------------------------------------- unusual
function Unusual() {
  const [rows, setRows] = useState<UnusualOptionEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setBusy(true);
    setError(null);
    try {
      setRows((await fetchUnusualOptions(30)).events);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <details className="options-section">
      <summary>
        <span className="panel-title">Unusual activity</span>
        <span className="panel-count">{rows.length || "not loaded"}</span>
      </summary>
      <div className="options-unusual-body">
        <p className="hint">
          Outsized prints across the US market — the one view here not about a symbol
          you already picked. Volume over open interest above 1 means the day’s trading
          exceeded the entire standing book, which is new positioning rather than churn.
        </p>
        <button type="button" onClick={() => void load()} disabled={busy}>
          {busy ? "Loading…" : "Load"}
        </button>
        {error && <p className="error">{error}</p>}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Symbol</th><th>Type</th><th>Strike</th><th>DTE</th>
                  <th>Price</th><th>Volume</th>
                  <th><Term hint="Volume divided by open interest. Above 1 means the day's trading exceeded the whole standing book.">Vol/OI</Term></th>
                  <th>IV</th><th>Filled</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={`${r.option_code}-${i}`}>
                    <td>{r.symbol}</td>
                    <td>{r.option_type}</td>
                    <td>{num(r.strike_price, 2)}</td>
                    <td>{r.dte ?? "--"}</td>
                    <td>{money(r.price)}</td>
                    <td>{r.volume ?? "--"}</td>
                    <td>{num(r.vo_ratio, 2)}</td>
                    <td>{num(r.iv, 1)}</td>
                    <td className="hint">{r.fill_time}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </details>
  );
}

export default function OptionsPage() {
  const [ticker, setTicker] = useState("");
  // Debounced, so typing "NFLX" asks about NFLX rather than about N, NF, NFL
  // and NFLX in turn -- three of those are not symbols, and each one costs a
  // round trip and flashes an error banner as the next letter lands.
  const symbol = useDebounced(ticker.trim().toUpperCase(), 400);
  useDocumentTitle(symbol ? `${symbol} options` : "Options");

  return (
    <div className="options-page">
      <Positions />

      <div className="options-head">
        <SymbolInput value={ticker} onChange={setTicker} placeholder="Symbol (e.g. NFLX)" />
        <a className="hint" href="/options/sim">Position simulator →</a>
        <a className="hint" href="/options/backtest">Strategy backtests →</a>
        {!symbol && (
          <span className="hint">
            US and HK only — this account’s gateway has no AU options feed
          </span>
        )}
      </div>

      <Volatility symbol={symbol} />
      <VolHistory symbol={symbol} />
      <Chain symbol={symbol} />
      <Unusual />
    </div>
  );
}

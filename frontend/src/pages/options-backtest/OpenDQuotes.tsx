import { legName, legsOf, money, type Preview, type StrategySpec, type Structure } from "./api";

// The sim's "current data" panel: the chosen contracts' live quotes, and what
// opening the whole package would cost right now. Quote only.

const decimal = (n: number | null | undefined) => (n == null ? "" : Number(n).toLocaleString("en-US", { maximumFractionDigits: 4 }));

export default function OpenDQuotes({ preview, spec, structure, fee, slippage, units }: {
  preview: Preview; spec: StrategySpec; structure: Structure; fee: number; slippage: number; units: number;
}) {
  const legs = legsOf(spec, structure);
  const legFor = (i: number) => legs.find((l) => l.name === preview.contracts[i]?.role) ?? legs[i];

  let estimate = 0;
  let missing = false;
  preview.quotes.forEach((q, i) => {
    const leg = legFor(i);
    const price = leg.side > 0 ? q.ask : q.bid;
    if (price == null) { missing = true; return; }
    estimate += leg.side * leg.count * (price + leg.side * slippage) * 100 * units + leg.count * fee * units;
  });

  return (
    <section className="s-panel s-opend-market" aria-label="Selected OpenD option quotes">
      <div className="s-section-heading">
        <div>
          <p className="s-eyebrow">Moomoo OpenD · current data</p>
          <h2>{preview.symbol.replace(/^US\./, "")} · {spec.label}</h2>
        </div>
        <span className="s-pill s-soft">Quote only</span>
      </div>
      <p className="s-hint">
        Stock {money(preview.spot)} · {preview.expiry}{preview.back_expiry ? ` and ${preview.back_expiry}` : ""} expiry ·
        observed {new Date(preview.observed_at).toLocaleString()}
      </p>
      <div className="s-table-scroll">
        <table>
          <thead><tr><th>Leg / strike</th><th>Bid</th><th>Ask</th><th>Bid / ask size</th><th>IV</th><th>Delta</th><th>Gamma</th>
            <th>Theta</th><th>Vega</th><th>Open interest</th><th>Volume</th></tr></thead>
          <tbody>
            {preview.quotes.map((q, i) => {
              const c = preview.contracts[i];
              const leg = legFor(i);
              return (
                <tr key={q.contract}>
                  <td>
                    {leg.side > 0 ? "Buy" : "Sell"} {leg.count > 1 ? `${leg.count} × ` : ""}{legName(leg.label, leg.option_type, leg.count).toLowerCase()} {money(c.strike)}
                    <small>{c.code.replace(/^US\./, "")}{c.expiry ? ` · ${c.expiry}` : ""} · {q.source_update_time || "no source time"}</small>
                    {q.quality_issue && <small className="s-negative">{q.quality_issue.replaceAll("_", " ")}</small>}
                  </td>
                  <td>{money(q.bid)}</td><td>{money(q.ask)}</td>
                  <td>{decimal(q.bid_size)} / {decimal(q.ask_size)}</td>
                  <td>{q.iv_percent == null ? "" : `${decimal(q.iv_percent)}%`}</td>
                  <td>{decimal(q.delta)}</td><td>{decimal(q.gamma)}</td><td>{decimal(q.theta)}</td><td>{decimal(q.vega)}</td>
                  <td>{decimal(q.open_interest)}</td><td>{decimal(q.volume)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="s-message s-info">
        {missing ? "Entry cost unavailable: one or more required quotes are missing."
          : `Indicative entry ${estimate >= 0 ? "debit" : "credit"}: ${money(Math.abs(estimate))} for ${units} unit${units === 1 ? "" : "s"}, including entry fees and slippage. A snapshot estimate, not an execution.`}
      </p>
      <p className="s-hint">Prices are per share; sizes are contracts. IV is the percentage supplied by OpenD. Missing fields stay blank. Quotes depend on your market-data permissions and may be stale outside market hours.</p>
    </section>
  );
}

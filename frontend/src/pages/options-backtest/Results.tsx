import { useMemo, useState } from "react";
import {
  EARNINGS_NAMES, EXIT_NAMES, SOURCE_NAMES, SPLIT_NAMES, legName, legsOf, money, pct, strategyName,
  type LedgerRow, type Metrics, type RunResult, type StrategySpec,
} from "./api";

// One saved comparison, read the way its numbers deserve: the period it was
// judged on first (validation when there is one), the matched trades every
// target shares, and the trades that could not be paired kept in view rather
// than dropped. Laid out and worded as market_lab_sim's results were.

const PAGE = 20;

function ReturnChart({ rows }: { rows: { target: number; value: number }[] }) {
  if (!rows.length) return <p className="s-hint">No matched completed returns to chart.</p>;
  let low = Math.min(0, ...rows.map((r) => r.value));
  let high = Math.max(0, ...rows.map((r) => r.value));
  if (low === high) { low = -0.01; high = 0.01; }
  const x = (v: number) => 130 + ((v - low) / (high - low)) * 375;
  const zero = x(0);
  const height = rows.length * 46 + 42;
  return (
    <svg viewBox={`0 0 630 ${height}`} role="img" aria-label="Average net return by profit target">
      <line x1={zero} y1={3} x2={zero} y2={height - 28} stroke="var(--s-axis)" />
      {rows.map((r, i) => {
        const y = 9 + i * 46, end = x(r.value);
        return (
          <g key={r.target}>
            <text x={5} y={y + 18} fill="var(--s-chart-label)" fontSize={12}>{pct(r.target)} target</text>
            <rect x={Math.min(end, zero)} y={y} width={Math.max(1, Math.abs(end - zero))} height={27} rx={4}
                  fill={r.value < 0 ? "var(--s-bar-down)" : "var(--s-bar-up)"} />
            <text x={521} y={y + 18} fill="var(--s-td-strong)" fontSize={12} fontWeight={600}>{pct(r.value)}</text>
          </g>
        );
      })}
      <text x={130} y={height - 5} fill="var(--s-chart-faint)" fontSize={10}>{pct(low)}</text>
      <text x={505} y={height - 5} textAnchor="end" fill="var(--s-chart-faint)" fontSize={10}>{pct(high)}</text>
    </svg>
  );
}

const ISSUES: Record<string, string> = {
  missing_executable_exit: "No executable quote completed the exit within the allowed window.",
  no_executable_entry_pair: "No moment had an executable quote for every leg at once.",
  credit_entry: "Entered for a credit, so there is no debit to measure returns against.",
  no_positive_loss_basis: "No positive maximum loss at these fills, so returns cannot be measured against it.",
};

const tone = (v: number | null | undefined) => (v == null ? "" : v >= 0 ? "s-positive" : "s-negative");

export default function Results({ result, spec, stale }: { result: RunResult; spec: StrategySpec | undefined; stale: string | null }) {
  const s = result.summary;
  const strangle = !spec || spec.independent_exits;
  const legs = spec ? legsOf(spec, s.structure ?? { capital_basis: 1000 }) : [];
  const basisKind = s.return_basis_kind ?? spec?.return_basis ?? "capital";
  const splits = useMemo(() => [...new Set(s.scores.map((r) => r.split))], [s]);
  const [split, setSplit] = useState(splits.includes("validation") ? "validation" : splits[0]);
  const [stock, setStock] = useState("");
  const [page, setPage] = useState(0);

  const scores = s.scores.filter((r) => r.split === split);
  const ledger = result.ledger.filter((r) => r.split === split && (!stock || r.symbol === stock));
  const metric = (row: (typeof scores)[number]): Metrics => (stock ? row.by_symbol[stock] ?? { trades: 0 } as Metrics : row.paired_metrics);
  const entries = new Set(ledger.map((r) => r.trade_id));
  const paired = new Set(ledger.filter((r) => r.paired_eligible).map((r) => r.trade_id));
  const pages = Math.max(1, Math.ceil(ledger.length / PAGE));
  const current = Math.min(page, pages - 1);
  const unlimited = result.ledger.some((r) => r.expiry_loss_type === "unlimited");

  let selection = s.selected_target_from_training == null
    ? "No target was selected. Add a validation date to choose on earlier trades and evaluate on later ones."
    : `Selected on earlier trades across all stocks: ${pct(s.selected_target_from_training)}, by mean net return before the cutoff. Later results did not affect that choice.`;
  if (s.validation_start && s.selected_target_from_training == null) {
    selection = "No target could be selected: there are no matched, completed training trades before this cutoff.";
  }
  if (split === "purged") selection += " These trades cross the cutoff and are excluded from target selection and validation.";

  const basis = strangle
    ? "Targets apply to each leg’s purchase premium before fees; position returns use the combined entry debit including entry fees."
    : basisKind === "max_loss"
      ? "Targets and returns use net package profit/loss ÷ each trade’s maximum loss at expiry, from its own entry fills and entry fees."
      : basisKind === "debit"
        ? "Targets and returns use net package profit/loss ÷ the net debit paid at entry. Entries made for a credit are skipped."
        : `Targets and returns use net package profit/loss ÷ reference capital (${money(s.structure?.capital_basis)} per unit). That is not margin or maximum loss.`
          + (unlimited ? " Upside loss is unlimited for this structure." : " Each trade’s intact-contract expiry loss is under View legs.");

  const earnings = useMemo(() => {
    const groups = new Map<string, number[]>();
    for (const row of ledger.filter((r) => r.paired_eligible)) {
      const key = JSON.stringify([row.earnings_group, row.take_profit]);
      groups.set(key, [...(groups.get(key) ?? []), Number(row.net_return)]);
    }
    return [...groups].map(([key, values]) => {
      const [group, target] = JSON.parse(key) as [string, number];
      return { group, target, n: values.length, mean: values.reduce((a, b) => a + b, 0) / values.length };
    });
  }, [ledger]);

  const rules = s.rules;
  const settings: [string, string][] = [
    ["Strategy", strategyName(spec, s.structure, s.strategy ?? "strangle")],
    ["Profit targets", s.targets.map((t) => pct(t)).join(", ")],
    ["Stop loss", rules.stop_loss == null ? "None" : pct(Number(rules.stop_loss))],
    ...(strangle
      ? [["Remaining leg", ({ hold: "Keep its rules", close: "Close it", breakeven: "Add breakeven stop" } as Record<string, string>)[String(rules.remaining_leg)] ?? "—"],
         ["Time after first exit", rules.remaining_max_minutes == null ? "No extra limit" : `${rules.remaining_max_minutes} minutes`]] as [string, string][]
      : [["Return basis", basisKind === "capital" ? `Reference capital, ${money(s.structure?.capital_basis)} per unit`
          : basisKind === "debit" ? "Net debit paid" : "Maximum loss at expiry"],
         ["Exit policy", "Close all legs together"]] as [string, string][]),
    ["Fee per contract per side", money(Number(rules.fee_per_contract))],
    ["Slippage per share", money(Number(rules.slippage_per_share))],
    ["Maximum quote age", `${rules.max_quote_age_seconds} seconds`],
    ["Entry / exit retry", `${rules.entry_window_seconds} / ${rules.exit_window_seconds} seconds`],
    ["Validation starts", s.validation_start ?? "No validation split"],
    ["Bootstrap seed", String(s.seed)],
  ];
  const quality: Record<string, string> = {
    input_rows: "Quote rows supplied", usable_session_rows: "Usable in-session rows",
    invalid_price_or_size_rows: "Invalid prices or sizes", stale_rows: "Stale quote rows", outside_session_rows: "Outside-session rows",
  };
  const exitName = (row: LedgerRow, key: string) =>
    EXIT_NAMES[String(row[key])] ?? (row.status === "skipped" ? "Not entered" : "Open");

  return (
    <section aria-label="Comparison results">
      <div className="s-result-heading">
        <div>
          <p className="s-eyebrow">Comparison results</p>
          <h2>{s.input_symbols.map((x) => x.replace(/^US\./, "")).join(", ")} · {strategyName(spec, s.structure, s.strategy ?? "strangle")}</h2>
          <p className="s-hint">{s.input_trades} entries · {s.targets.length} targets · saved {new Date(s.created_at).toLocaleString()}</p>
        </div>
        <span className="s-pill">{SOURCE_NAMES[s.source]}</span>
      </div>
      {stale && <p className="s-message s-info" role="status">{stale}</p>}
      <p className="s-message s-warning">
        {s.source === "synthetic_mechanics_only"
          ? "Synthetic demonstration. These invented prices test the mechanics; they do not establish a profitable target or predict any stock."
          : s.source === "moomoo_opend_recording"
            ? "Replay of locally recorded OpenD snapshots. Sampling can miss moves between observations; this is not a forecast or a full historical options dataset."
            : "Historical quote replay. Results depend on the accuracy and coverage of the uploaded files. Missing exits stay incomplete."}
      </p>
      <p className="s-message s-info">{basis}</p>

      <div className="s-metrics-grid">
        <div className="s-metric"><small>Entries evaluated</small><strong>{entries.size}</strong></div>
        <div className="s-metric"><small>Complete for every target</small><strong>{paired.size}</strong></div>
        <div className="s-metric"><small>Excluded from pairing</small>
          <strong className={entries.size - paired.size ? "s-negative" : ""}>{entries.size - paired.size}</strong></div>
      </div>
      <div className="s-result-filters">
        <div>
          <label htmlFor="s-split">Evaluation period</label>
          <select id="s-split" value={split} onChange={(e) => { setSplit(e.target.value); setPage(0); }}>
            {splits.map((x) => <option key={x} value={x}>{SPLIT_NAMES[x] ?? x}</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="s-stock">Stock</label>
          <select id="s-stock" value={stock} onChange={(e) => { setStock(e.target.value); setPage(0); }}>
            <option value="">All stocks</option>
            {s.input_symbols.map((x) => <option key={x} value={x}>{x.replace(/^US\./, "")}</option>)}
          </select>
        </div>
      </div>
      <p className="s-message s-info">{selection}</p>

      <section className="s-panel">
        <div className="s-section-heading"><h3>Average net return</h3><span className="s-small s-muted">{strangle ? "Both options" : "All legs"} · after costs</span></div>
        <div className="s-chart">
          <ReturnChart rows={scores.map((r) => ({ target: r.take_profit, value: metric(r).mean_net_return }))
            .filter((r): r is { target: number; value: number } => r.value != null)} />
        </div>
        <p className="s-hint">Each bar uses entries completed for every target. Higher hit rates alone do not establish better returns.</p>
      </section>

      <section className="s-panel">
        <h3>Profit target comparison</h3>
        <div className="s-table-scroll">
          <table>
            <thead><tr><th>Target</th><th>Paired trades</th><th>Net return</th><th>Mean profit/loss</th><th>Position wins</th>
              <th>{strangle ? "Both targets hit" : "Package target hit"}</th><th>Worst 5% return</th></tr></thead>
            <tbody>
              {scores.map((r) => {
                const m = metric(r);
                return (
                  <tr key={r.take_profit}>
                    <td>{pct(r.take_profit)}</td>
                    <td>{m.trades}</td>
                    <td className={tone(m.mean_net_return)}>{pct(m.mean_net_return)}</td>
                    <td>{money(m.mean_net_pnl)}</td>
                    <td>{pct(m.position_win_rate)}</td>
                    <td>{pct(strangle ? m.both_targets_hit_rate : m.package_target_hit_rate)}</td>
                    <td>{pct(m.worst_5pct_mean_return)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="s-hint">{paired.size
          ? "The same completed entries are used for every target, so the targets are compared on identical trades. Investigate excluded trades before drawing conclusions."
          : "No entries completed for every target in this view. Check the trade outcomes for skipped entries or missing exits; no return is inferred for them."}</p>
      </section>

      <section className="s-panel">
        <h3>Difference between targets</h3>
        <div className="s-intervals">
          {stock ? <p className="s-muted">Intervals are calculated across all stocks in the run. Choose All stocks to see them.</p>
            : (s.paired_differences[split] ?? []).length === 0 ? <p className="s-muted">No matched target comparison is available for this period.</p>
              : (s.paired_differences[split] ?? []).map((d) => (
                <p key={`${d.target}-${d.baseline_target}`}>
                  <b>{pct(d.target)} versus {pct(d.baseline_target)}:</b> {(100 * d.mean_net_return_difference).toFixed(2)} percentage points in mean net return.{" "}
                  {d.interval_95 ? `Approximate 95% interval ${(100 * d.interval_95[0]).toFixed(2)} to ${(100 * d.interval_95[1]).toFixed(2)} points.`
                    : "Too few trades for an interval (needs 30 paired trades and five blocks)."}
                </p>))}
        </div>
        <p className="s-hint">Intervals use blocks of neighbouring trades. Small samples and overlapping trades limit what these results establish.</p>
      </section>

      <section className="s-panel">
        <div className="s-section-heading"><h3>Trade outcomes</h3><a className="s-text-link" href={result.downloads.trades} download>Download CSV ↓</a></div>
        <div className="s-table-scroll">
          <table className="s-ledger-table">
            <thead><tr><th>Trade / stock</th><th>Target</th><th>Status</th>
              {strangle ? <><th>Call exit</th><th>Put exit</th></> : <th>Exit</th>}
              <th>Net profit/loss</th><th>Net return</th><th>Details</th></tr></thead>
            <tbody>
              {ledger.slice(current * PAGE, (current + 1) * PAGE).map((row, i) => (
                <tr key={`${row.trade_id}-${row.take_profit}-${i}`}>
                  <td>{String(row.trade_id)}<small>{String(row.symbol).replace(/^US\./, "")}</small></td>
                  <td>{pct(Number(row.take_profit))}</td>
                  <td>
                    <span className={`s-status-badge${row.status === "closed" ? "" : row.status === "skipped" ? " s-skipped" : " s-incomplete"}`}>{String(row.status)}</span>
                    {!row.paired_eligible && <small>Excluded from pairing</small>}
                  </td>
                  {strangle
                    ? <><td>{exitName(row, "call_exit_reason")}</td><td>{exitName(row, "put_exit_reason")}</td></>
                    : <td>{exitName(row, "package_exit_reason")}</td>}
                  <td className={tone(row.net_pnl as number | null)}>{money(row.net_pnl as number | null)}</td>
                  <td>{pct(row.net_return as number | null)}</td>
                  <td>
                    <details>
                      <summary>View legs</summary>
                      {(strangle ? [{ name: "call", label: "Call", option_type: "call", count: 1 }, { name: "put", label: "Put", option_type: "put", count: 1 }] : legs)
                        .map((leg) => (
                          <p key={leg.name}>
                            {legName(leg.label, leg.option_type, leg.count)}{strangle ? "" : ` × ${row[`${leg.name}_quantity`]}`}: {String(row[`${leg.name}_contract`]).replace(/^US\./, "")}
                            {row[`${leg.name}_expiry_at`] ? ` (expires ${String(row[`${leg.name}_expiry_at`]).slice(0, 10)})` : ""}.
                            {" "}Entry {money(row[`${leg.name}_entry_price`] as number | null)}; exit {money(row[`${leg.name}_exit_price`] as number | null)};
                            {" "}net profit/loss {money(row[`${leg.name}_net_pnl`] as number | null)}.
                          </p>
                        ))}
                      {!strangle && (
                        <p>Entry cash flow {money(row.entry_cashflow as number | null)} (positive = credit). Intact-contract maximum expiry loss:{" "}
                          {row.expiry_loss_type === "unlimited" ? "unlimited" : row.expiry_loss_type === "not_single_expiry" ? "not defined across two expiries"
                            : row.max_expiry_loss == null ? "not entered" : money(row.max_expiry_loss as number)}.
                          {row.capital_basis != null ? ` Return basis ${money(row.capital_basis as number)}.` : ""}</p>
                      )}
                      <p>Entry {String(row.entry_at ?? "not entered")}; planned final exit {String(row.planned_exit_at)}.</p>
                      {row.issue && <p>{ISSUES[String(row.issue)] ?? String(row.issue)}</p>}
                    </details>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="s-pagination">
          <button type="button" className="s-button s-small-button" disabled={current === 0} onClick={() => setPage(current - 1)}>← Previous</button>
          <span className="s-hint">{ledger.length} outcomes · Page {current + 1} of {pages}</span>
          <button type="button" className="s-button s-small-button" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>Next →</button>
        </div>
        <p className="s-hint">Incomplete positions have no full-position return. Skipped entries and exclusions remain visible.</p>
      </section>

      <section className="s-panel">
        <h3>Earnings groups</h3>
        <p className="s-hint">Based on the planned holding window. Missing earnings dates are unknown.</p>
        <div className="s-table-scroll">
          <table>
            <thead><tr><th>Group</th><th>Target</th><th>Paired trades</th><th>Mean net return</th></tr></thead>
            <tbody>{earnings.map((g) => (
              <tr key={`${g.group}-${g.target}`}><td>{EARNINGS_NAMES[g.group] ?? g.group}</td><td>{pct(g.target)}</td>
                <td>{g.n}</td><td className={tone(g.mean)}>{pct(g.mean)}</td></tr>))}</tbody>
          </table>
        </div>
      </section>

      <section className="s-panel">
        <details>
          <summary>Data quality, run settings &amp; assumptions</summary>
          <div className="s-quality-grid">
            {Object.entries(s.data_quality).map(([k, v]) => <p key={k}><b>{v.toLocaleString()}</b>{quality[k] ?? k}</p>)}
          </div>
          <h4>Settings for this result</h4>
          <dl>{settings.map(([k, v]) => <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
          <h4>Interpretation</h4>
          <ul className="s-assumptions s-hint">{s.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          <a className="s-text-link" href={result.downloads.summary} download>Download full summary ↓</a>
        </details>
      </section>
    </section>
  );
}

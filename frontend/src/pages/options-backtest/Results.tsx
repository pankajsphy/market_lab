import { useMemo, useState } from "react";
import {
  Badge, Callout, DataTable, DefinitionList, Panel, QuietNote, Section, Stat, StatRow,
} from "../../components/ui/primitives";
import {
  EARNINGS_NAMES, EXIT_NAMES, SOURCE_NAMES, SPLIT_NAMES, isSpread, money, pct, strategyName,
  type LedgerRow, type Metrics, type RunResult,
} from "./api";

// One saved comparison, read the way its numbers deserve: the period it was
// judged on first (validation when there is one), the matched trades every
// target shares, and the trades that could not be paired kept in view rather
// than dropped.

const PAGE = 20;

function ReturnBars({ rows }: { rows: { target: number; value: number }[] }) {
  if (!rows.length) return <QuietNote>No matched completed returns to chart.</QuietNote>;
  let low = Math.min(0, ...rows.map((r) => r.value));
  let high = Math.max(0, ...rows.map((r) => r.value));
  if (low === high) { low = -0.01; high = 0.01; }
  const x = (v: number) => 130 + ((v - low) / (high - low)) * 375;
  const zero = x(0);
  const height = rows.length * 46 + 42;
  return (
    <svg viewBox={`0 0 630 ${height}`} role="img" aria-label="Average net return by profit target" className="return-bars">
      <line x1={zero} y1={3} x2={zero} y2={height - 28} stroke="var(--line)" />
      {rows.map((r, i) => {
        const y = 9 + i * 46, end = x(r.value);
        return (
          <g key={r.target}>
            <text x={5} y={y + 18} fill="var(--muted)" fontSize={12}>{pct(r.target)} target</text>
            <rect x={Math.min(end, zero)} y={y} width={Math.max(1, Math.abs(end - zero))} height={27} rx={4}
                  fill={r.value < 0 ? "var(--down)" : "var(--up)"} />
            <text x={521} y={y + 18} fill="var(--ink-soft)" fontSize={12}>{pct(r.value)}</text>
          </g>
        );
      })}
      <text x={130} y={height - 5} fill="var(--faint)" fontSize={10}>{pct(low)}</text>
      <text x={505} y={height - 5} textAnchor="end" fill="var(--faint)" fontSize={10}>{pct(high)}</text>
    </svg>
  );
}

export default function Results({ result, stale }: { result: RunResult; stale: string | null }) {
  const s = result.summary;
  const spread = isSpread(s.strategy);
  const legs = spread ? ["long", "short"] : ["call", "put"];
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

  let selection = s.selected_target_from_training == null
    ? "No target was selected. Add a validation date to choose on earlier trades and evaluate on later ones."
    : `Selected on earlier trades across all stocks: ${pct(s.selected_target_from_training)}, by mean net return before the cutoff. Later results did not affect that choice.`;
  if (s.validation_start && s.selected_target_from_training == null) {
    selection = "No target could be selected: there are no matched, completed training trades before this cutoff.";
  }
  if (split === "purged") selection += " These trades cross the cutoff and are excluded from target selection and validation.";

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
    ["Profit targets", s.targets.map((t) => pct(t)).join(", ")],
    ["Stop loss", rules.stop_loss == null ? "None" : pct(Number(rules.stop_loss))],
    ...(spread
      ? [["Strategy", strategyName(s.strategy, s.structure)], ["Reference capital per unit", money(s.structure?.capital_basis)],
         ["Exit policy", "Close all legs together"]] as [string, string][]
      : [["Remaining leg", ({ hold: "Keep its rules", close: "Close it", breakeven: "Add breakeven stop" } as Record<string, string>)[String(rules.remaining_leg)] ?? "—"],
         ["Time after first exit", rules.remaining_max_minutes == null ? "No extra limit" : `${rules.remaining_max_minutes} minutes`]] as [string, string][]),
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
  const exitName = (row: LedgerRow, leg: string) =>
    EXIT_NAMES[String(row[`${leg}_exit_reason`])] ?? (row.status === "skipped" ? "Not entered" : "Open");

  return (
    <div className="stack">
      <Panel
        title={`${s.input_symbols.map((x) => x.replace(/^US\./, "")).join(", ")} · ${strategyName(s.strategy, s.structure)}`}
        subtitle={`${s.input_trades} entries · ${s.targets.length} targets · saved ${new Date(s.created_at).toLocaleString()}`}
        actions={<Badge tone={s.source === "synthetic_mechanics_only" ? "warn" : "info"}>{SOURCE_NAMES[s.source]}</Badge>}
      >
        <Section>
          <div className="stack-tight">
            {stale && <Callout tone="info">{stale}</Callout>}
            <Callout tone="warn">
              {s.source === "synthetic_mechanics_only"
                ? "Synthetic demonstration. These invented prices test the mechanics; they do not establish a profitable target or predict any stock."
                : s.source === "moomoo_opend_recording"
                  ? "Replay of locally recorded OpenD snapshots. Sampling can miss moves between observations; this is not a forecast or a full historical options dataset."
                  : "Historical quote replay. Results depend on the accuracy and coverage of the uploaded files. Missing exits stay incomplete."}
            </Callout>
            <QuietNote>
              {spread
                ? `Targets and returns use net package P/L ÷ reference capital (${money(s.structure?.capital_basis)} per unit). That is not margin or maximum loss.`
                  + (s.strategy === "ratio_spread" && s.structure?.option_type === "call" ? " This call ratio spread has unlimited upside loss." : " Each trade's intact-contract expiry loss is under View legs.")
                : "Targets apply to each leg’s purchase premium before fees; position returns use the combined entry debit including entry fees."}
            </QuietNote>
          </div>
        </Section>
        <Section>
          <StatRow>
            <Stat label="Entries evaluated" value={entries.size} />
            <Stat label="Complete for every target" value={paired.size} />
            <Stat label="Excluded from pairing" value={entries.size - paired.size} tone={entries.size - paired.size ? "warn" : undefined} />
          </StatRow>
        </Section>
        <Section>
          <div className="form-row">
            <div className="form-field">
              <label htmlFor="bt-split">Evaluation period</label>
              <select id="bt-split" className="input" value={split} onChange={(e) => { setSplit(e.target.value); setPage(0); }}>
                {splits.map((x) => <option key={x} value={x}>{SPLIT_NAMES[x] ?? x}</option>)}
              </select>
            </div>
            <div className="form-field">
              <label htmlFor="bt-stock">Stock</label>
              <select id="bt-stock" className="input" value={stock} onChange={(e) => { setStock(e.target.value); setPage(0); }}>
                <option value="">All stocks</option>
                {s.input_symbols.map((x) => <option key={x} value={x}>{x.replace(/^US\./, "")}</option>)}
              </select>
            </div>
          </div>
          <QuietNote>{selection}</QuietNote>
        </Section>
      </Panel>

      <Panel title="Average net return" subtitle="Both legs · after costs · entries completed for every target">
        <Section>
          <ReturnBars rows={scores.map((r) => ({ target: r.take_profit, value: metric(r).mean_net_return }))
            .filter((r): r is { target: number; value: number } => r.value != null)} />
        </Section>
      </Panel>

      <Panel title="Profit target comparison">
        <DataTable label="Profit target comparison">
          <thead><tr><th>Target</th><th className="num">Paired trades</th><th className="num">Net return</th><th className="num">Mean P/L</th>
            <th className="num">Position wins</th><th className="num">{spread ? "Package target hit" : "Both targets hit"}</th><th className="num">Worst 5%</th></tr></thead>
          <tbody>
            {scores.map((r) => {
              const m = metric(r);
              return (
                <tr key={r.take_profit}>
                  <td className="cell-main">{pct(r.take_profit)}</td>
                  <td className="num">{m.trades}</td>
                  <td className={`num ${m.mean_net_return == null ? "" : m.mean_net_return >= 0 ? "up" : "down"}`}>{pct(m.mean_net_return)}</td>
                  <td className="num">{money(m.mean_net_pnl)}</td>
                  <td className="num">{pct(m.position_win_rate)}</td>
                  <td className="num">{pct(spread ? m.package_target_hit_rate : m.both_targets_hit_rate)}</td>
                  <td className="num">{pct(m.worst_5pct_mean_return)}</td>
                </tr>
              );
            })}
          </tbody>
        </DataTable>
        <Section>
          <QuietNote>{paired.size
            ? "The same completed entries are used for every target, so the targets are compared on identical trades. Investigate excluded trades before drawing conclusions."
            : "No entries completed for every target in this view. Check the trade outcomes for skipped entries or missing exits; no return is inferred for them."}</QuietNote>
        </Section>
      </Panel>

      <Panel title="Difference between targets" subtitle="Intervals use blocks of neighbouring trades; small samples and overlapping trades limit what they establish.">
        <Section>
          {stock ? <QuietNote>Intervals are calculated across all stocks in the run. Choose All stocks to see them.</QuietNote>
            : (s.paired_differences[split] ?? []).length === 0 ? <QuietNote>No matched target comparison is available for this period.</QuietNote>
              : <ul className="plain-list">{(s.paired_differences[split] ?? []).map((d) => (
                <li key={`${d.target}-${d.baseline_target}`}>
                  {pct(d.target)} versus {pct(d.baseline_target)}: {(100 * d.mean_net_return_difference).toFixed(2)} percentage points in mean net return.{" "}
                  {d.interval_95 ? `Approximate 95% interval ${(100 * d.interval_95[0]).toFixed(2)} to ${(100 * d.interval_95[1]).toFixed(2)} points.`
                    : "Too few trades for an interval (needs 30 paired trades and five blocks)."}
                </li>))}</ul>}
        </Section>
      </Panel>

      <Panel title="Trade outcomes" actions={<a className="btn small" href={result.downloads.trades} download>Download CSV</a>}>
        <DataTable label="Trade outcomes">
          <thead><tr><th>Trade / stock</th><th>Target</th><th>Status</th><th>{spread ? "Long exit" : "Call exit"}</th>
            <th>{spread ? "Short exit" : "Put exit"}</th><th className="num">Net P/L</th><th className="num">Net return</th><th>Legs</th></tr></thead>
          <tbody>
            {ledger.slice(current * PAGE, (current + 1) * PAGE).map((row, i) => (
              <tr key={`${row.trade_id}-${row.take_profit}-${i}`}>
                <td><span className="cell-main">{String(row.trade_id)}</span><span className="cell-sub">{String(row.symbol)}</span></td>
                <td>{pct(Number(row.take_profit))}</td>
                <td>
                  <Badge tone={row.status === "closed" ? "good" : row.status === "skipped" ? "neutral" : "warn"}>{String(row.status)}</Badge>
                  {!row.paired_eligible && <span className="cell-sub">Excluded from pairing</span>}
                </td>
                <td>{exitName(row, legs[0])}</td>
                <td>{exitName(row, legs[1])}</td>
                <td className={`num ${row.net_pnl == null ? "" : Number(row.net_pnl) >= 0 ? "up" : "down"}`}>{money(row.net_pnl as number | null)}</td>
                <td className="num">{pct(row.net_return as number | null)}</td>
                <td>
                  <details className="evidence">
                    <summary>View legs</summary>
                    <div className="leg-detail">
                      {legs.map((leg) => (
                        <p key={leg}>
                          {leg[0].toUpperCase() + leg.slice(1)}{spread ? ` × ${row[`${leg}_quantity`]}` : ""}: {String(row[`${leg}_contract`])}.
                          {" "}Entry {money(row[`${leg}_entry_price`] as number | null)}; exit {money(row[`${leg}_exit_price`] as number | null)};
                          {" "}net P/L {money(row[`${leg}_net_pnl`] as number | null)}.{row[`${leg}_exit_at`] ? ` Exited ${row[`${leg}_exit_at`]}.` : ""}
                        </p>
                      ))}
                      {spread && <p>Entry cash flow {money(row.entry_cashflow as number | null)} (positive = credit). Intact-contract maximum expiry loss:{" "}
                        {row.expiry_loss_type === "unlimited" ? "unlimited" : row.max_expiry_loss == null ? "not entered" : money(row.max_expiry_loss as number)}.</p>}
                      <p>Entry {String(row.entry_at ?? "not entered")}; planned final exit {String(row.planned_exit_at)}.</p>
                      {row.issue && <p>{row.issue === "missing_executable_exit" ? "No executable quote completed the exit within the allowed window."
                        : "No simultaneous executable entry pair was available."}</p>}
                    </div>
                  </details>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
        <Section>
          <div className="button-row">
            <button className="btn small" disabled={current === 0} onClick={() => setPage(current - 1)}>Previous</button>
            <span className="hint">{ledger.length} outcomes · page {current + 1} of {pages}</span>
            <button className="btn small" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>Next</button>
          </div>
        </Section>
      </Panel>

      <Panel title="Earnings groups" subtitle="Based on the planned holding window. Missing earnings dates are unknown.">
        <DataTable label="Earnings groups">
          <thead><tr><th>Group</th><th>Target</th><th className="num">Paired trades</th><th className="num">Mean net return</th></tr></thead>
          <tbody>{earnings.map((g) => (
            <tr key={`${g.group}-${g.target}`}><td>{EARNINGS_NAMES[g.group] ?? g.group}</td><td>{pct(g.target)}</td>
              <td className="num">{g.n}</td><td className="num">{pct(g.mean)}</td></tr>))}</tbody>
        </DataTable>
      </Panel>

      <Panel>
        <Section>
          <details className="evidence">
            <summary>Data quality, run settings &amp; assumptions</summary>
            <div className="stack-tight" style={{ marginTop: 10 }}>
              <DefinitionList items={Object.entries(s.data_quality).map(([k, v]) => [quality[k] ?? k, v.toLocaleString()])} />
              <DefinitionList items={settings} />
              <ul className="plain-list">{s.notes.map((n) => <li key={n}>{n}</li>)}</ul>
              <a href={result.downloads.summary} download>Download summary JSON</a>
            </div>
          </details>
        </Section>
      </Panel>
    </div>
  );
}

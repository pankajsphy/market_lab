import { useEffect, useMemo, useState } from "react";
import Plot from "react-plotly.js";
import { Link, useSearchParams } from "react-router-dom";
import { fetchStopRisk } from "../api";
import { themedLayout } from "../chartTheme";
import { Select } from "../components/ui/controls";
import {
  Badge, Callout, DataTable, DefinitionList, Evidence, Page, PageHeader, Panel, QuietNote, Section, Stat, StatRow,
} from "../components/ui/primitives";
import type { StopRiskOutcome, StopRiskReading } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";
import { token, useTheme } from "../useTheme";

// How likely a short's stop is to be hit, answered three ways and never
// blended: the stock's own history, the closed form at implied and realised
// vol, and the regime simulation. Which of them to trust is not argued here --
// the walk-forward validation decides it, and the page says what it found.

const pct = (v: number | null | undefined, d = 1) =>
  v === null || v === undefined ? "—" : `${(v * 100).toFixed(d)}%`;
const signed = (v: number, d = 1) => `${v >= 0 ? "+" : ""}${(v * 100).toFixed(d)}%`;

const METHOD_LABEL: Record<string, string> = {
  hist_all: "History, all days",
  hist_regime: "History, today's regime",
  cf_realised: "Closed form at realised vol",
  cf_iv: "Closed form at implied vol",
  sim_full: "Simulation, all extensions",
  sim_no_ohlc_days: "Simulation without real days",
  sim_no_earnings: "Simulation without earnings",
  sim_no_pooled_prior: "Simulation without pooled prior",
  sim_no_dirichlet: "Simulation without uncertainty",
  sim_no_recency: "Simulation without recency",
  sim_baseline: "Simulation, no extensions",
};

const STRATS = ["short_stop", "stop_and_reverse", "no_stop"] as const;

function FanChart({ o, stop, sessions, earningsStep }: { o: StopRiskOutcome; stop: number; sessions: number; earningsStep: number | null }) {
  const { resolved: theme } = useTheme();
  const x = Array.from({ length: sessions + 1 }, (_, i) => i);
  const band = (lo: string, hi: string, color: string, name: string) => [
    { x, y: [1, ...o.fan[hi]], type: "scatter", mode: "lines", line: { width: 0 }, showlegend: false, hoverinfo: "skip" },
    { x, y: [1, ...o.fan[lo]], type: "scatter", mode: "lines", line: { width: 0 }, fill: "tonexty", fillcolor: color, name },
  ];
  const data = [
    ...band("5", "95", "rgba(74,144,217,0.15)", "5–95% of closes"),
    ...band("25", "75", "rgba(74,144,217,0.30)", "25–75%"),
    { x, y: [1, ...o.fan["50"]], type: "scatter", mode: "lines", name: "median close", line: { color: token("--primary"), width: 2 } },
    { x, y: [1, ...o.high_fan["95"]], type: "scatter", mode: "lines", name: "95th pct of highs",
      line: { color: token("--st-warn-fg"), width: 1.2, dash: "dot" } },
  ];
  const shapes: Record<string, unknown>[] = [{ type: "line", x0: 0, x1: sessions, y0: stop, y1: stop,
    line: { color: token("--st-bad-fg"), width: 1.5, dash: "dash" } }];
  if (earningsStep) shapes.push({ type: "line", x0: earningsStep, x1: earningsStep, yref: "paper", y0: 0, y1: 1,
    line: { color: token("--muted"), width: 1, dash: "dot" } });
  return (
    <Plot data={data as Plotly.Data[]} useResizeHandler style={{ width: "100%" }} config={{ displayModeBar: false, responsive: true }}
          layout={themedLayout({
            autosize: true, height: 300, margin: { l: 48, r: 16, t: 8, b: 36 }, shapes,
            xaxis: { title: { text: "sessions ahead" }, dtick: 1 }, yaxis: { title: { text: "price ÷ today's close" }, tickformat: ".2f" },
            legend: { orientation: "h", y: -0.25 }, hovermode: "x unified",
            annotations: [{ x: sessions, y: stop, text: `stop ${pct(stop - 1, 0)}`, showarrow: false, xanchor: "right", yanchor: "bottom",
                            font: { color: token("--st-bad-fg"), size: 11 } }],
          }, theme)} />
  );
}

function PnlChart({ o }: { o: StopRiskOutcome }) {
  const { resolved: theme } = useTheme();
  const colors = [token("--primary"), token("--st-warn-fg"), token("--muted")];
  const data = STRATS.map((k, i) => {
    const s = o[k];
    const mids = s.histogram_edges.slice(0, -1).map((e, j) => ((e + s.histogram_edges[j + 1]) / 2) * 100);
    const total = s.histogram.reduce((a, b) => a + b, 0) || 1;
    return { x: mids, y: s.histogram.map((v) => v / total), type: "scatter", mode: "lines", line: { shape: "hvh", color: colors[i], width: 1.6 },
             name: s.label };
  });
  return (
    <Plot data={data as Plotly.Data[]} useResizeHandler style={{ width: "100%" }} config={{ displayModeBar: false, responsive: true }}
          layout={themedLayout({ autosize: true, height: 260, margin: { l: 48, r: 16, t: 8, b: 36 },
            xaxis: { title: { text: "P&L, % of entry" }, ticksuffix: "%" }, yaxis: { title: { text: "share of paths" }, tickformat: ".0%" },
            legend: { orientation: "h", y: -0.3 } }, theme)} />
  );
}

function ReliabilityChart({ r }: { r: NonNullable<StopRiskReading["verdict"]> }) {
  const { resolved: theme } = useTheme();
  const colors = [token("--primary"), token("--st-warn-fg")];
  const data = [
    { x: [0, 1], y: [0, 1], type: "scatter", mode: "lines", line: { color: token("--line"), dash: "dot" }, name: "perfect", hoverinfo: "skip" },
    ...Object.entries(r.reliability).map(([m, bins], i) => ({
      x: bins.map((b) => b.predicted), y: bins.map((b) => b.observed), text: bins.map((b) => `n=${b.n}`),
      type: "scatter", mode: "lines+markers", name: METHOD_LABEL[m] ?? m, line: { color: colors[i % 2] },
    })),
  ];
  const max = Math.max(0.05, ...Object.values(r.reliability).flat().flatMap((b) => [b.predicted, b.observed])) * 1.1;
  return (
    <Plot data={data as Plotly.Data[]} useResizeHandler style={{ width: "100%" }} config={{ displayModeBar: false, responsive: true }}
          layout={themedLayout({ autosize: true, height: 260, margin: { l: 48, r: 16, t: 8, b: 36 },
            xaxis: { title: { text: "predicted" }, tickformat: ".0%", range: [0, max] },
            yaxis: { title: { text: "happened" }, tickformat: ".0%", range: [0, max] },
            legend: { orientation: "h", y: -0.3 } }, theme)} />
  );
}

export default function StopRiskPage() {
  const [params, setParams] = useSearchParams();
  const symbol = (params.get("symbol") ?? "").toUpperCase();
  const [stopPct, setStopPct] = useState(Number(params.get("stop") ?? 20));
  const [sessions, setSessions] = useState(Number(params.get("sessions") ?? 5));
  const [borrow, setBorrow] = useState(Number(params.get("borrow") ?? 0));
  const [measure, setMeasure] = useState<"real" | "implied">("real");
  const [data, setData] = useState<StopRiskReading | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useDocumentTitle(symbol ? `${symbol} stop risk` : "Stop risk");

  const load = (refresh = false) => {
    if (!symbol) return;
    setBusy(true);
    setError(null);
    fetchStopRisk(symbol, { stop: 1 + stopPct / 100, sessions, borrowBps: borrow, refresh })
      .then(setData, (e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  useEffect(() => { setData(null); load(); }, [symbol]);

  const apply = () => {
    setParams({ symbol, stop: String(stopPct), sessions: String(sessions), borrow: String(borrow) });
    load();
  };

  const o = data ? (measure === "implied" && data.model.implied ? data.model.implied : data.model.real) : null;
  const v = data?.verdict;
  const best = v?.best_method;
  const methodValue = useMemo(() => {
    if (!data) return {} as Record<string, number | null>;
    return {
      hist_all: data.history.all?.rate ?? null, hist_regime: data.history.regime?.rate ?? null,
      cf_iv: data.closed_form.at_iv, cf_realised: data.closed_form.at_realised,
      [`sim_${data.model.variant}`]: data.model.real.touch,
    } as Record<string, number | null>;
  }, [data]);

  if (!symbol) {
    return <Page><PageHeader eyebrow="Stop risk" title="Pick a ticker" subtitle={<>Open this from a ticker on the <Link to="/research">Research</Link> page or the Screener’s squeeze table.</>} /></Page>;
  }

  const headline = data && o
    ? `A ${pct(data.stop - 1, 0)} stop on a short is hit within ${data.sessions} session${data.sessions === 1 ? "" : "s"} on ${pct(o.touch)} of ${measure === "implied" ? "market-implied" : "model"} paths`
    : `${symbol} stop risk`;

  return (
    <Page>
      <PageHeader
        back={<Link className="back-link" to={`/research?symbol=${encodeURIComponent(symbol)}`}>← {symbol} research</Link>}
        eyebrow={`Stop risk · ${symbol}`}
        title={headline}
        subtitle={data ? <>
          {measure === "implied" ? "Market-implied: moves scaled to today’s ATM implied vol, no drift — what option prices imply, not a forecast." : "Real-world: the stock’s own days, resampled by regime."}{" "}
          {v ? <>Best calibrated in validation: <strong>{METHOD_LABEL[v.best_method] ?? v.best_method}</strong>{v.best_beats_history ? ", ahead of plain history beyond noise." : " — but not ahead of plain history beyond noise."}</> : "Not yet validated — the weekly task measures which method to trust."}
        </> : undefined}
      />

      <Panel>
        <Section>
          <div className="stop-controls">
            <label>Stop <input type="number" min={1} max={200} value={stopPct} onChange={(e) => setStopPct(Number(e.target.value))} />%</label>
            <label>within <input type="number" min={1} max={60} value={sessions} onChange={(e) => setSessions(Number(e.target.value))} /> sessions</label>
            <label>borrow <input type="number" min={0} max={500} step={1} value={borrow} onChange={(e) => setBorrow(Number(e.target.value))} /> bps/day</label>
            <div className="form-field-inline">
              <Select label="Measure" value={measure} onChange={(m) => setMeasure(m as "real" | "implied")}
                      options={[{ value: "real", label: "Real-world" },
                                { value: "implied", label: data && !data.model.implied ? "Market-implied (no IV)" : "Market-implied" }]} />
            </div>
            <button className="btn primary" disabled={busy} onClick={apply}>{busy ? "Computing…" : "Apply"}</button>
            <button className="btn" disabled={busy} onClick={() => load(true)}>Recompute</button>
            {data && <span className="hint">As of {data.as_of} close {data.close.toFixed(2)}{data.cached ? " · from cache" : ""}</span>}
          </div>
        </Section>
      </Panel>

      {error && <Callout tone="bad">{error}</Callout>}
      {!data ? <QuietNote>{busy ? "Simulating 20,000 paths…" : "Loading…"}</QuietNote> : (
        <>
          {measure === "implied" && !data.model.implied && (
            <Callout tone="warn">No implied volatility stored for {symbol} (no listed options, or not a US name), so only real-world answers exist.</Callout>
          )}
          <StatRow>
            <Stat label="History, all days" value={pct(data.history.all?.rate)}
                  caption={data.history.all ? `n=${data.history.all.n}, ${data.history.all.from} → ${data.history.all.to}` : "no history"}
                  tone={best === "hist_all" ? "good" : undefined} />
            <Stat label={`History, ${data.regime.today} days`} value={pct(data.history.regime?.rate)}
                  caption={data.history.regime ? `n=${data.history.regime.n}` : "too few"} tone={best === "hist_regime" ? "good" : undefined} />
            <Stat label="Closed form at implied vol" value={pct(data.closed_form.at_iv, 2)}
                  caption={data.closed_form.iv ? `IV ${pct(data.closed_form.iv)}` : "no IV"} tone={best === "cf_iv" ? "good" : undefined} />
            <Stat label="Model, real-world" value={pct(data.model.real.touch)}
                  caption={`variant: ${data.model.variant}`} tone={best?.startsWith("sim_") ? "good" : undefined} />
            <Stat label="Model, market-implied" value={pct(data.model.implied?.touch ?? null)} caption={data.model.implied ? "scaled to IV" : "no IV"} />
          </StatRow>
          {v && <QuietNote>Green marks the method with the best walk-forward Brier score ({v.methods[0]?.n.toLocaleString()} predictions, measured {v.run_date}). In {data.regime.today} regimes specifically, the best was {METHOD_LABEL[v.best_in_regime ?? ""] ?? v.best_in_regime ?? "—"}.</QuietNote>}

          <Panel title="What each strategy did across the same paths" subtitle={`Short one unit at ${data.close.toFixed(2)}; P&L as % of entry, after ${data.borrow_bps} bps/day borrow while short.`}>
            <DataTable label="Strategies">
              <thead><tr><th>Strategy</th><th className="num">Stop hit</th><th className="num">Median day</th><th className="num">Gapped through</th>
                <th className="num">Worst seen (median / 95th)</th><th className="num">P&L 5% / 50% / 95%</th><th className="num">Mean</th><th className="num">Worst 5% avg</th></tr></thead>
              <tbody>
                {o && STRATS.map((k) => {
                  const s = o[k];
                  return (
                    <tr key={k}>
                      <td className="cell-main">{s.label}</td>
                      <td className="num">{pct(s.touch)}</td>
                      <td className="num">{s.time_to_stop ? s.time_to_stop.median.toFixed(0) : "—"}</td>
                      <td className="num">{pct(s.gap_fills, 0)}</td>
                      <td className="num">{signed(s.max_adverse.median)} / {signed(s.max_adverse.p95)}</td>
                      <td className="num">{signed(s.pnl.p5)} / {signed(s.pnl.p50)} / {signed(s.pnl.p95)}</td>
                      <td className="num">{signed(s.pnl.mean, 2)}</td>
                      <td className="num">{signed(s.pnl.cvar5)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
            <Section><QuietNote>The stop triggers on the day’s high and fills at the stop or, if the stock opened above it, at the open — “gapped through” is how often that happened. Stop-and-reverse then goes long at that same fill until the horizon.</QuietNote></Section>
          </Panel>

          <div className="grid-2">
            <Panel title="Paths" subtitle={data.model.earnings_step ? `Earnings react on session ${data.model.earnings_step} (dotted line), drawn from ${data.model.earnings_pool} past reactions.` : `Next report ${data.model.next_report ?? "unknown"} — outside the horizon.`}>
              <Section>{o && <FanChart o={o} stop={data.stop} sessions={data.sessions} earningsStep={data.model.earnings_step} />}</Section>
            </Panel>
            <Panel title="P&L across paths">
              <Section>{o && <PnlChart o={o} />}</Section>
            </Panel>
          </div>

          <div className="grid-2">
            <Panel title="Which method to trust" subtitle={v ? `Walk-forward, measured ${v.run_date}, ${v.scope === "with_iv" ? "among names with implied vol" : "across all names"}, every method on the same ${v.methods[0]?.n.toLocaleString()} predictions. Lower Brier is better. “vs history” is the Brier difference ×10⁴ against the stock’s own base rate, with a 95% interval across tickers; “beats” only when the whole interval is below zero.` : undefined}>
              {v ? (
                <>
                  <DataTable label="Calibration">
                    <thead><tr><th>Method</th><th className="num">Brier</th><th className="num">Skill</th><th className="num">vs history (95%)</th><th className="num">Predicted / happened</th><th className="num">Today</th></tr></thead>
                    <tbody>
                      {v.methods.map((m) => (
                        <tr key={m.method}>
                          <td>{METHOD_LABEL[m.method] ?? m.method}{m.method === v.best_method && <> <Badge tone="good">best</Badge></>}</td>
                          <td className="num">{m.brier.toFixed(4)}</td>
                          <td className="num">{m.skill === null ? "—" : signed(m.skill, 1)}</td>
                          <td className="num">{m.delta === null ? "reference" : <>
                            {(m.delta * 1e4).toFixed(1)} <span className="cell-sub">[{(m.delta_lo! * 1e4).toFixed(1)}, {(m.delta_hi! * 1e4).toFixed(1)}]{m.beats_history ? " · beats" : ""}</span></>}</td>
                          <td className="num">{pct(m.mean_predicted)} / {pct(m.observed)}</td>
                          <td className="num">{pct(methodValue[m.method] ?? null)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </DataTable>
                  <Section><ReliabilityChart r={v} /></Section>
                </>
              ) : <Section><QuietNote>Not validated yet. Enable “Measure squeeze & stop-risk models” in Tasks; until then the full simulation is used.</QuietNote></Section>}
            </Panel>

            <Panel title={`Regime: ${data.regime.today}`} subtitle={`Realised vol ${pct(data.regime.realised_vol)} · squeeze-score band ${data.regime.band ?? "unknown"}`}>
              <Section>
                <DataTable label="Transition counts">
                  <thead><tr><th>from \ to</th>{data.regime.names.map((n) => <th key={n} className="num">{n}</th>)}</tr></thead>
                  <tbody>
                    {data.regime.counts.map((row, i) => (
                      <tr key={i}>
                        <td className={data.regime.names[i] === data.regime.today ? "cell-main" : ""}>{data.regime.names[i]}</td>
                        {row.map((c, j) => <td key={j} className="num">{c.toFixed(0)} <span className="cell-sub">{pct(data.regime.probabilities[i][j], 0)}{data.regime.prior ? ` · prior ${pct(data.regime.prior[i][j], 0)}` : ""}</span></td>)}
                      </tr>
                    ))}
                  </tbody>
                </DataTable>
              </Section>
              <Section>
                <DefinitionList items={[
                  ["Simulation", `${data.model.paths.toLocaleString()} paths, variant “${data.model.variant}”`],
                  ["Extensions", Object.entries(data.model.flags).filter(([, on]) => on).map(([k]) => k.replace(/_/g, " ")).join(", ") || "none"],
                  ["Earnings", data.model.next_report ? `next report ${data.model.next_report}${data.model.earnings_step ? ` (session ${data.model.earnings_step})` : ""}` : "no report known"],
                ]} />
                {data.model.notes.map((n) => <QuietNote key={n}>{n}</QuietNote>)}
                <Evidence summary="Full reading" data={data} />
              </Section>
            </Panel>
          </div>
          <QuietNote>
            Daily bars only: a stop that would have triggered and reversed within one session is seen as a trigger, never as a near miss. Real-world resamples
            this stock’s own days, weighted toward the last year; it cannot produce a day worse than the stock has had. Market-implied is what option prices
            imply, not a forecast.
          </QuietNote>
        </>
      )}
    </Page>
  );
}

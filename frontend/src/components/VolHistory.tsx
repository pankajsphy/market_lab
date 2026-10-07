import { useEffect, useMemo, useState } from "react";
import Plot from "react-plotly.js";
import { fetchVolHistory } from "../api";
import { themedLayout } from "../chartTheme";
import type { VolHistory as VolHistoryData, VolHistorySummary } from "../types";
import { token, useTheme } from "../useTheme";
import Term from "./Term";

// IV against what the stock then did. The overview above says where IV is
// today; this says whether that level is cheap or rich *for this name*, from
// up to three years of the broker's own daily history.
//
// Three lines, because the comparison that matters is not IV against
// trailing realised (the overview's spread) but IV against the realised move
// that FOLLOWED it -- what each day's options were actually charging for.
// That last line ends 21 sessions before today: those windows haven't closed.

const RANGES = [
  { label: "1 year", sessions: 252 },
  { label: "3 years", sessions: 1000 },
] as const;

function ordinal(v: number): string {
  const n = Math.round(v);
  const s = n % 100 >= 10 && n % 100 <= 20 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
  return `${n}${s}`;
}

/** The summary in sentences -- the same reading the brief gets. */
function readings(s: VolHistorySummary): string[] {
  const out: string[] = [];
  if (s.iv != null && s.iv_percentile != null) {
    const where = s.iv_percentile === 0 ? "the lowest of the past year"
      : s.iv_rank === 100 ? "the highest of the past year"
        : `higher than on ${s.iv_percentile.toFixed(0)}% of the past year's sessions`;
    out.push(`IV ${s.iv.toFixed(1)}% is ${where} (range ${s.iv_year_low?.toFixed(1)}–${s.iv_year_high?.toFixed(1)}).`);
  }
  const v = s.vrp;
  if (v?.median_year != null && v.share_overpriced_year != null) {
    out.push(
      `Over the past year, options priced more movement than the next ${v.forward_sessions} sessions delivered on `
      + `${v.share_overpriced_year.toFixed(0)}% of days, by a median ${v.median_year >= 0 ? "+" : ""}${v.median_year.toFixed(1)} points.`,
    );
  }
  if (s.iv_minus_hv30 != null && s.spread_percentile != null) {
    const reading = s.spread_percentile >= 80 ? "rich for this name"
      : s.spread_percentile <= 20 ? "thin for this name" : "ordinary for this name";
    out.push(
      `Today IV sits ${s.iv_minus_hv30 >= 0 ? "+" : ""}${s.iv_minus_hv30.toFixed(1)} points over 30-day realised — `
      + `the ${ordinal(s.spread_percentile)} percentile of its year, ${reading}.`,
    );
  }
  if (s.put_call_oi != null && s.put_call_oi_percentile != null) {
    out.push(`Put/call open interest ${s.put_call_oi.toFixed(2)} is the ${ordinal(s.put_call_oi_percentile)} percentile of its year.`);
  }
  return out;
}

export default function VolHistory({ symbol }: { symbol: string }) {
  const { resolved: theme } = useTheme();
  const [sessions, setSessions] = useState<number>(252);
  const [data, setData] = useState<VolHistoryData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!symbol) return;
    let cancelled = false;
    setBusy(true);
    setError(null);
    fetchVolHistory(symbol, sessions)
      .then((d) => { if (!cancelled) setData(d); })
      .catch((e) => { if (!cancelled) setError((e as Error).message); })
      .finally(() => { if (!cancelled) setBusy(false); });
    return () => { cancelled = true; };
  }, [symbol, sessions]);

  const traces = useMemo(() => {
    const rows = data?.series ?? [];
    const x = rows.map((r) => r.session);
    return [
      { x, y: rows.map((r) => r.iv), name: "Implied vol", type: "scatter", mode: "lines",
        line: { color: token("--primary"), width: 2 } },
      { x, y: rows.map((r) => r.hv30), name: "30-day realised (trailing)", type: "scatter", mode: "lines",
        line: { color: token("--faint"), width: 1.2 } },
      { x, y: rows.map((r) => r.realised_after), name: "Realised over the next 21 sessions", type: "scatter",
        mode: "lines", line: { color: token("--st-warn-fg"), width: 1.4, dash: "dot" } },
    ];
    // Re-read the tokens when the theme flips.
  }, [data, theme]);

  if (!symbol) return null;
  if (error) return <p className="error">{error}</p>;
  if (!data) return busy ? <p className="hint">Loading volatility history…</p> : null;
  if (!data.covered || data.listed === false) return data.detail ? <p className="hint">{data.detail}</p> : null;

  const s = data.summary!;
  return (
    <section className="options-section vol-history">
      <div className="options-head">
        <span className="panel-title">
          <Term hint="From moomoo's daily history, stored locally. IV is the 30-day at-the-money implied figure; realised is a 21-session close-to-close measure, annualised.">
            {`${symbol} volatility history`}
          </Term>
        </span>
        <div className="segmented" role="radiogroup" aria-label="Range">
          {RANGES.map((r) => (
            <button key={r.label} type="button" role="radio" aria-checked={sessions === r.sessions}
                    className={sessions === r.sessions ? "on" : ""} onClick={() => setSessions(r.sessions)}>
              {r.label}
            </button>
          ))}
        </div>
      </div>
      <ul className="vol-readings">
        {readings(s).map((line) => <li key={line}>{line}</li>)}
      </ul>
      <Plot
        data={traces as Plotly.Data[]}
        layout={themedLayout({
          autosize: true, height: 300, margin: { l: 44, r: 16, t: 8, b: 32 },
          yaxis: { title: { text: "% annualised" }, rangemode: "tozero" },
          legend: { orientation: "h", y: -0.18 },
          hovermode: "x unified",
        }, theme)}
        config={{ displayModeBar: false, responsive: true }}
        useResizeHandler
        style={{ width: "100%" }}
      />
      <p className="hint">
        Where the solid line runs above the dotted one, options charged for more movement than came. The dotted line
        stops {s.vrp?.forward_sessions ?? 21} sessions before today because those windows have not finished.
        {" "}{s.sessions} sessions stored, {s.first_session} to {s.last_session}.
        {data.note && <> {data.note}.</>}
      </p>
    </section>
  );
}

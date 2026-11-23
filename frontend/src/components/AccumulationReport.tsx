import { useEffect, useState } from "react";
import { fetchAccumulation } from "../api";
import type { AccumulationReading, AccumulationReport as Report } from "../types";

// Is the stock being accumulated or distributed? Read from the tape (money
// flow, close location, volume) against its sector, beside who is short.
//
// Every reading is the last *completed* session's -- a session still trading
// is dropped server-side, because its close and volume describe a morning --
// and each carries its percentile within the stock's own past year. That says
// how unusual today is for this stock, which a bare CMF of -0.29 cannot; it
// does not say what happens next, and nothing here claims to.
//
// The short-interest line is the same feed the Short interest panel ranks,
// drawn over the same months as the price so the two can be read together.

const pct = (v: number) => `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%`;

const ROWS: [keyof Report["readings"], string, (v: number) => string, string][] = [
  ["cmf", "Money flow (CMF)", (v) => v.toFixed(3), "Volume weighted by where each close sat in its range; below zero means closes near the lows on volume."],
  ["clv", "Close location", (v) => v.toFixed(2), "Last session: +1 closed at the high, −1 at the low."],
  ["up_down_volume", "Up/down volume", (v) => `${v.toFixed(2)}×`, "Volume on up closes over volume on down closes."],
  ["volume_contraction", "Volume 5d / 20d", (v) => `${v.toFixed(2)}×`, "Below 1 means recent volume is drying up."],
  ["stock_return", "Return", pct, ""],
  ["benchmark_return", "Sector return", pct, ""],
  ["relative_return", "Relative to sector", pct, "Stock return minus benchmark return over the same sessions."],
];

function Meter({ reading }: { reading: AccumulationReading | undefined }) {
  if (reading?.percentile == null) return <span className="hint">—</span>;
  return (
    <span className="accumulation-meter" title={`${reading.percentile.toFixed(0)}th percentile of its past year`}>
      <span className="accumulation-track"><span style={{ left: `${reading.percentile}%` }} /></span>
      <span className="hint">p{reading.percentile.toFixed(0)}</span>
    </span>
  );
}

/** Close (left axis) and reported short interest (right axis) over the same dates. */
function PriceVsShorts({ report }: { report: Report }) {
  const price = report.price;
  if (price.length < 2) return null;
  const start = price[0].date;
  const shorts = (report.shorts.points ?? []).filter((p) => p.date >= start);
  const W = 320, H = 150, L = 34, R = 34, T = 8, B = 20;
  const t = (d: string) => Date.parse(d);
  const t0 = t(start), t1 = t(price[price.length - 1].date);
  const x = (d: string) => L + ((t(d) - t0) / (t1 - t0 || 1)) * (W - L - R);
  const lo = Math.min(...price.map((p) => p.close)), hi = Math.max(...price.map((p) => p.close));
  const y = (v: number) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
  const sLo = Math.min(...shorts.map((p) => p.percent)), sHi = Math.max(...shorts.map((p) => p.percent));
  const pad = (sHi - sLo) * 0.1 || 0.5;
  const ys = (v: number) => T + (1 - (v - (sLo - pad)) / (sHi - sLo + 2 * pad)) * (H - T - B);
  const line = (pts: [number, number][]) => pts.map(([a, b], i) => `${i ? "L" : "M"}${a.toFixed(1)},${b.toFixed(1)}`).join("");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="accumulation-chart" role="img"
         aria-label={`${report.symbol} close and reported short interest since ${start}`}>
      <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke="var(--line)" />
      <path d={line(price.map((p) => [x(p.date), y(p.close)]))} fill="none" stroke="var(--primary)" strokeWidth={1.6} />
      {shorts.length > 1 && <path d={line(shorts.map((p) => [x(p.date), ys(p.percent)]))} fill="none" stroke="var(--down)" strokeWidth={1.4} />}
      {shorts.length > 0 && shorts.length <= 40 && shorts.map((p) => <circle key={p.date} cx={x(p.date)} cy={ys(p.percent)} r={1.8} fill="var(--down)" />)}
      <text x={L - 4} y={y(hi) + 4} textAnchor="end" fontSize={9} fill="var(--primary)">{hi.toFixed(2)}</text>
      <text x={L - 4} y={y(lo) + 3} textAnchor="end" fontSize={9} fill="var(--primary)">{lo.toFixed(2)}</text>
      {shorts.length > 0 && <>
        <text x={W - R + 4} y={ys(sHi) + 4} fontSize={9} fill="var(--down)">{sHi.toFixed(1)}%</text>
        <text x={W - R + 4} y={ys(sLo) + 3} fontSize={9} fill="var(--down)">{sLo.toFixed(1)}%</text>
      </>}
      <text x={L} y={H - 5} fontSize={9} fill="var(--muted)">{start}</text>
      <text x={W - R} y={H - 5} fontSize={9} fill="var(--muted)" textAnchor="end">{price[price.length - 1].date}</text>
    </svg>
  );
}

export default function AccumulationReport({ symbol }: { symbol: string | null }) {
  const [state, setState] = useState<{ symbol: string; report: Report | null; error: string | null } | null>(null);

  useEffect(() => {
    if (!symbol) return;
    let active = true;
    fetchAccumulation(symbol)
      .then((report) => { if (active) setState({ symbol, report, error: null }); })
      .catch((err: Error) => { if (active) setState({ symbol, report: null, error: err.message }); });
    return () => { active = false; };
  }, [symbol]);

  if (!symbol) return null;
  const current = state?.symbol === symbol ? state : null;
  const r = current?.report;
  const b = r?.benchmark;

  return (
    <div className="accumulation">
      <div className="short-interest-head">
        <span className="claude-target">{symbol} accumulation</span>
        {r && <span className="hint">session {r.session}</span>}
      </div>
      {!current && <p className="hint">Reading completed sessions…</p>}
      {current?.error && <p className="error">{current.error}</p>}
      {r && (
        <>
          <p className="hint">
            {r.window}-session window
            {b?.available ? <> · against {b.name}{b.broad ? " (sector unknown, so the broad market)" : ""}</>
              : " · no benchmark data, so no relative reading"}
          </p>
          <table className="accumulation-table">
            <tbody>
              {ROWS.filter(([key]) => r.readings[key]).map(([key, label, show, help]) => {
                const reading = r.readings[key];
                return (
                  <tr key={key} title={help || undefined}>
                    <th scope="row">{key === "stock_return" ? `${r.window}-session return` : label}</th>
                    <td className="num">{reading?.value == null ? "—" : show(reading.value)}</td>
                    <td><Meter reading={reading} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="hint">Percentiles place each reading within this stock’s own past year. They describe; they do not predict.</p>

          <PriceVsShorts report={r} />
          <div className="accumulation-legend hint">
            <span><i style={{ background: "var(--primary)" }} />Close</span>
            {r.shorts.available && <span><i style={{ background: "var(--down)" }} />Reported short interest ({r.shorts.source})</span>}
          </div>
          {r.shorts.available ? <p className="hint">Short interest: {r.shorts.lag}.</p>
            : <p className="hint">No short-interest line: {r.shorts.detail}</p>}
        </>
      )}
    </div>
  );
}

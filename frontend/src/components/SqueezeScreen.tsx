import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { fetchSqueezeJob, fetchSqueezeScreen, fetchStopRisk, fetchStopRiskCached, startSqueezeScreen } from "../api";
import { useSort } from "../useSort";
import type { SqueezeJob, SqueezeScreen as ScreenData, SqueezeScreenRow, StopRiskCached } from "../types";
import SortableHeader from "./SortableHeader";

// The highest squeeze scores, market-wide or across the watchlist.
//
// The score is the circulated formula -- short-interest points (60 at 20%+)
// plus days-to-cover points (40 at 5+) -- and it saturates: on 2026-10-12, 94
// US common stocks sat at the 100 cap. So the order among them is stated
// (short interest, then days to cover) rather than left to chance, and every
// column sorts. The only percentages on the page are measured ones.

type Key = "position" | "symbol" | "price" | "short_percent" | "days_to_cover" | "score" | "change_5d" | "stop_risk";

const COLUMNS: { key: Key; label: string }[] = [
  { key: "position", label: "#" },
  { key: "symbol", label: "Ticker" },
  { key: "score", label: "Squeeze score" },
  { key: "short_percent", label: "Short % of float" },
  { key: "days_to_cover", label: "Days to cover" },
  { key: "price", label: "Price" },
  { key: "change_5d", label: "5-day change" },
  { key: "stop_risk", label: "Stop risk (+20%, 5d)" },
];

const SOURCES = [
  { value: "market", label: "Whole US market" },
  { value: "watchlist", label: "Watchlist" },
] as const;

function num(v: number | null, digits = 1, suffix = ""): string {
  return v === null || v === undefined ? "--" : `${v.toFixed(digits)}${suffix}`;
}

export default function SqueezeScreen() {
  const [source, setSource] = useState<"market" | "watchlist">("market");
  const [k, setK] = useState(50);
  const [data, setData] = useState<ScreenData | null>(null);
  const [job, setJob] = useState<SqueezeJob | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchSqueezeScreen(source).then(setData).catch((e) => setError((e as Error).message));
  }, [source]);

  useEffect(() => { setData(null); load(); }, [load]);
  useEffect(() => { fetchSqueezeJob().then(setJob).catch(() => undefined); }, []);

  useEffect(() => {
    if (job?.status !== "running") return;
    const id = window.setInterval(() => {
      fetchSqueezeJob().then((next) => {
        setJob(next);
        if (next.status !== "running") load();
      }).catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(id);
  }, [job?.status, load]);

  const run = async () => {
    setError(null);
    try {
      setJob(await startSqueezeScreen(source, k));
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const rows = data?.rows ?? [];
  // Stop risk comes from the daily task's cached readings; a row without one
  // can be computed on the spot (a few seconds) and is cached from then on.
  const [risk, setRisk] = useState<Record<string, StopRiskCached>>({});
  const [computing, setComputing] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (!rows.length) return;
    fetchStopRiskCached(rows.map((r) => r.symbol)).then(setRisk).catch(() => undefined);
  }, [data]);
  const compute = async (symbol: string) => {
    setComputing((s) => new Set(s).add(symbol));
    try {
      const r = await fetchStopRisk(symbol, { stop: 1.2, sessions: 5, borrowBps: 0 });
      setRisk((m) => ({ ...m, [symbol]: { as_of: r.as_of, history: r.history.all?.rate ?? null,
        history_regime: r.history.regime?.rate ?? null, model: r.model.real.touch, regime: r.regime.today } }));
    } catch (e) {
      setError(`${symbol}: ${(e as Error).message}`);
    } finally {
      setComputing((s) => { const n = new Set(s); n.delete(symbol); return n; });
    }
  };
  const { sorted, sortKey, sortDir, handleSort } = useSort<SqueezeScreenRow, Key>(
    rows, (r, key) => (key === "stop_risk" ? risk[r.symbol]?.model ?? null : r[key] ?? null), "position",
  );
  const running = job?.status === "running";
  const bands = data?.measured?.bands ?? [];
  const base = bands.find((b) => b.dimension === "all");
  const top = bands.find((b) => b.dimension === "score_band" && b.band === "75-100");

  return (
    <div className="squeeze-screen">
      <div className="squeeze-screen-bar">
        <div className="segmented" role="radiogroup" aria-label="Which names">
          {SOURCES.map((s) => (
            <button key={s.value} type="button" role="radio" aria-checked={source === s.value}
                    className={source === s.value ? "on" : ""} onClick={() => setSource(s.value)}>
              {s.label}
            </button>
          ))}
        </div>
        <label>
          Top
          <input type="number" min={1} max={500} value={k} onChange={(e) => setK(Number(e.target.value))}
                 disabled={running} />
        </label>
        <button type="button" className="run-btn" onClick={() => void run()} disabled={running}>
          {running ? "Screening…" : data?.screened_at ? "Screen again" : "Screen"}
        </button>
        {job?.status === "failed" && <span className="error">{job.error}</span>}
        {running && source === "watchlist" && (
          <span className="hint">About a minute: one short-interest report per ticker.</span>
        )}
      </div>

      {error && <p className="error">{error}</p>}

      {!data ? (
        <p className="hint">Loading…</p>
      ) : rows.length === 0 ? (
        <p className="hint">Nothing screened yet for this list. Press Screen.</p>
      ) : (
        <>
          <p className="hint">
            Screened {new Date(data.screened_at!).toLocaleString()} from the settlement report
            {rows[0].report_date ? ` of ${rows[0].report_date}` : ""}, which is published about eight business
            days after that date and updates twice a month.
            {data.capped > 0 && (
              <> <strong>{data.capped} names reach the 100 cap</strong>; ties are ordered by short interest,
                then days to cover. Sort any column.</>
            )}
          </p>
          <p className="hint">
            The squeeze score is short-interest points (60 at 20%+) plus days-to-cover points (40 at 5+). It is a
            score, not a probability.{" "}
            {base && top ? (
              <>Measured {data.measured!.run_date}: a 20% run-up within 20 sessions followed{" "}
                <strong>{(top.rate * 100).toFixed(0)}%</strong> of reports scoring 75–100 (n={top.n}
                {top.lb !== null && `, lower bound ${(top.lb * 100).toFixed(0)}%`}) against{" "}
                {(base.rate * 100).toFixed(0)}% of all reports. <strong>Most of that is volatility, not short
                interest</strong>: among stocks about as volatile, the top band adds roughly 10 points in the middle
                volatility range and next to nothing elsewhere. Open a ticker in Research for its same-volatility rate.</>
            ) : (
              <>What these scores have been worth is not measured yet.</>
            )}
          </p>
          <table className="holdings-table squeeze-table">
            <thead>
              <tr><SortableHeader columns={COLUMNS} sortKey={sortKey} sortDir={sortDir} onSort={handleSort} /></tr>
            </thead>
            <tbody>
              {sorted.map((r) => (
                <tr key={r.symbol}>
                  <td>{r.position}</td>
                  <td>
                    <Link to={`/research?symbol=${encodeURIComponent(r.symbol)}`}>{r.symbol}</Link>
                    {r.name && <span className="cell-sub">{r.name}</span>}
                  </td>
                  <td>{num(r.score, 0)}</td>
                  <td>{num(r.short_percent, 1, "%")}</td>
                  <td>{num(r.days_to_cover, 1)}</td>
                  <td>{r.price === null ? "--" : `$${r.price.toFixed(2)}`}</td>
                  <td className={r.change_5d === null ? "" : r.change_5d >= 0 ? "gain-positive" : "gain-negative"}>
                    {r.change_5d === null ? "--" : `${r.change_5d >= 0 ? "+" : ""}${r.change_5d.toFixed(1)}%`}
                  </td>
                  <td>
                    {risk[r.symbol] ? (
                      <Link to={`/research/stop-risk?symbol=${encodeURIComponent(r.symbol)}`}>
                        {(risk[r.symbol].model * 100).toFixed(1)}%
                        <span className="cell-sub">
                          history {risk[r.symbol].history === null ? "—" : `${(risk[r.symbol].history! * 100).toFixed(1)}%`} · {risk[r.symbol].regime}
                        </span>
                      </Link>
                    ) : (
                      <button type="button" className="btn small" disabled={computing.has(r.symbol)} onClick={() => void compute(r.symbol)}>
                        {computing.has(r.symbol) ? "…" : "Compute"}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

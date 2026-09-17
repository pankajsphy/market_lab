import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchBacktestCatalog, fetchBacktestJob, startBacktestRun } from "../api";
import Term from "./Term";
import type { BacktestCatalog, BacktestJob, BacktestRow } from "../types";

interface Props {
  ticker: string;
  onTickerChange: (value: string) => void;
}

// Backtest a grid of setups against a grid of timeframes, for one ticker.
//
// **Costs are the reason this screen looks different from the single-setup
// backtest.** Every figure the repo produced before now was gross, and
// docs/research_rigour.md measured what that was worth: at 1:1 R the breakeven
// win rate is 50.9% on swing but 54.5% intraday at 5bp. So the cost input
// defaults to 5, and whenever it is above zero the net win rate and net
// expectancy sit in the same row as the gross ones — the effect is shown, not
// left to be inferred.
//
// Zero reproduces the stored probability-sweep numbers exactly, which is worth
// knowing when comparing against docs/STRATEGIES.md.
//
// Results are never saved. The sweep's database is the measured record that
// Ask Claude reads from, and an ad-hoc run on one ticker has no business in it.
const POLL_MS = 3000;

function pct(value: number | null | undefined): string {
  return value === null || value === undefined ? "--" : `${(value * 100).toFixed(1)}%`;
}

function r(value: number | null | undefined): string {
  return value === null || value === undefined ? "--" : `${value >= 0 ? "+" : ""}${value.toFixed(3)}`;
}

function tone(value: number | null | undefined): string {
  if (value === null || value === undefined) return "";
  return value > 0 ? "gain-positive" : value < 0 ? "gain-negative" : "";
}

export default function BacktestPanel({ ticker, onTickerChange }: Props) {
  const [catalog, setCatalog] = useState<BacktestCatalog | null>(null);
  const [horizons, setHorizons] = useState<string[]>(["swing"]);
  const [setups, setSetups] = useState<string[]>([]);
  const [exitRule, setExitRule] = useState("fixed");
  const [stopMode, setStopMode] = useState("atr");
  const [stopValue, setStopValue] = useState(1);
  const [targetMode, setTargetMode] = useState("atr");
  const [targetValue, setTargetValue] = useState(1);
  const [costBps, setCostBps] = useState(5);
  const [job, setJob] = useState<BacktestJob | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchBacktestCatalog().then(setCatalog).catch((err) => setError((err as Error).message));
    // Picks up a run already in flight across a reload, like the screener.
    fetchBacktestJob().then(setJob).catch(() => undefined);
  }, []);

  const running = job?.status === "running";

  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => {
      fetchBacktestJob().then(setJob).catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [running]);

  // Only setups that declare at least one chosen timeframe. A setup says what
  // it is for; offering it on a timeframe it never claimed would fill the grid
  // with cells that bury the ones that matter.
  const eligible = useMemo(
    () => (catalog?.setups ?? []).filter((s) => s.horizons.some((h) => horizons.includes(h))),
    [catalog, horizons],
  );

  const chosen = useMemo(
    () => setups.filter((key) => eligible.some((s) => s.key === key)),
    [setups, eligible],
  );

  const cells = useMemo(() => {
    const byKey = new Map(eligible.map((s) => [s.key, s]));
    return chosen.reduce(
      (n, key) => n + horizons.filter((h) => byKey.get(key)?.horizons.includes(h)).length,
      0,
    );
  }, [chosen, horizons, eligible]);

  const toggle = (list: string[], value: string, set: (next: string[]) => void) =>
    set(list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);

  const run = useCallback(async () => {
    const symbol = ticker.trim().toUpperCase();
    if (!symbol || chosen.length === 0 || horizons.length === 0) return;
    setError(null);
    try {
      setJob(await startBacktestRun({
        ticker: symbol, setups: chosen, horizons,
        exit_rule: exitRule,
        stop_mode: stopMode, stop_value: stopValue,
        target_mode: targetMode, target_value: targetValue,
        cost_bps: costBps,
      }));
    } catch (err) {
      setError((err as Error).message);
    }
  }, [ticker, chosen, horizons, exitRule, stopMode, stopValue, targetMode, targetValue, costBps]);

  const rows: BacktestRow[] = job?.rows ?? [];
  const showNet = (job?.params?.cost_bps ?? 0) > 0;
  // In `rr` mode the target already is the ratio; otherwise it is only
  // knowable per-trade, so this is shown as a plan, not a promise.
  const plannedRr = targetMode === "rr"
    ? targetValue.toFixed(1)
    : stopMode === targetMode ? (targetValue / stopValue).toFixed(2) : "per trade";

  return (
    <div className="backtest-panel">
      <div className="backtest-controls">
        <label>
          Ticker
          <input
            value={ticker}
            placeholder="AAPL"
            onChange={(e) => onTickerChange(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void run(); }}
          />
        </label>

        <fieldset>
          <legend>Timeframes</legend>
          <div className="chip-row">
            {(catalog?.horizons ?? []).map((h) => (
              <label key={h.key} className={horizons.includes(h.key) ? "chip on" : "chip"}>
                <input
                  type="checkbox"
                  checked={horizons.includes(h.key)}
                  onChange={() => toggle(horizons, h.key, setHorizons)}
                />
                {h.key} <span className="hint">{h.ktype}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend>
            <Term>Stop</Term>
            <span className="hint"> planned R:R {plannedRr}</span>
          </legend>
          <div className="inline-form">
            <input
              type="number" min={0.1} step={0.1} value={stopValue}
              onChange={(e) => setStopValue(Number(e.target.value))}
            />
            <select value={stopMode} onChange={(e) => setStopMode(e.target.value)}>
              <option value="atr">× ATR</option>
              <option value="percent">% of entry</option>
            </select>
          </div>
        </fieldset>

        <fieldset>
          <legend><Term>Target</Term></legend>
          <div className="inline-form">
            <input
              type="number" min={0.1} step={0.1} value={targetValue}
              onChange={(e) => setTargetValue(Number(e.target.value))}
            />
            <select value={targetMode} onChange={(e) => setTargetMode(e.target.value)}>
              <option value="atr">× ATR</option>
              <option value="percent">% of entry</option>
              <option value="rr">× the stop (R)</option>
            </select>
          </div>
        </fieldset>

        <fieldset>
          <legend><Term>Exit rule</Term></legend>
          <select value={exitRule} onChange={(e) => setExitRule(e.target.value)}>
            {(catalog?.exit_rules ?? []).map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
        </fieldset>

        <fieldset>
          <legend><Term>Cost</Term></legend>
          <div className="inline-form">
            <input
              type="number" min={0} step={1} value={costBps}
              onChange={(e) => setCostBps(Number(e.target.value))}
            />
            <span className="hint">bps per side</span>
          </div>
        </fieldset>
      </div>

      <p className="hint">
        {costBps > 0
          ? `Net columns assume ${costBps}bp each way — commission plus half the spread. Gap-through fills are still assumed to fill at the stop, so net is optimistic too, just less so.`
          : "At zero cost these are gross figures, directly comparable with docs/STRATEGIES.md and the probability sweep."}
      </p>

      <fieldset className="setup-picker">
        <legend>
          Setups
          <span className="hint">
            {" "}{eligible.length} valid for the chosen timeframes · {chosen.length} selected
          </span>
        </legend>
        {horizons.length === 0 ? (
          <p className="hint">Pick a timeframe first — the setup list depends on it.</p>
        ) : (
          <div className="chip-row">
            {eligible.map((s) => (
              <label key={s.key} className={chosen.includes(s.key) ? "chip on" : "chip"} title={s.notes}>
                <input
                  type="checkbox"
                  checked={chosen.includes(s.key)}
                  onChange={() => toggle(setups, s.key, setSetups)}
                />
                {s.key}
                <span className="hint"> {s.horizons.filter((h) => horizons.includes(h)).join(",")}</span>
              </label>
            ))}
          </div>
        )}
        <div className="inline-form">
          <button type="button" onClick={() => setSetups(eligible.map((s) => s.key))} disabled={running}>
            Select all
          </button>
          <button type="button" onClick={() => setSetups([])} disabled={running}>Clear</button>
        </div>
      </fieldset>

      <div className="inline-form">
        <button type="button" onClick={() => void run()} disabled={running || cells === 0 || !ticker.trim()}>
          {running ? `Running ${job?.done ?? 0} / ${job?.total ?? 0}…` : `Backtest ${cells} combination${cells === 1 ? "" : "s"}`}
        </button>
        {catalog && cells > catalog.max_cells && (
          <span className="error">Over the {catalog.max_cells}-combination cap</span>
        )}
      </div>

      {error && <p className="error">{error}</p>}
      {job?.status === "failed" && <p className="error">{job.error}</p>}

      {rows.length > 0 && (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Setup</th>
                <th><Term>Timeframe</Term></th>
                <th><Term>Levels</Term></th>
                <th><Term>Filled</Term></th>
                <th><Term>Win rate</Term></th>
                <th><Term>Wilson LB</Term></th>
                <th><Term>Avg R</Term></th>
                {showNet && (
                  <>
                    <th><Term>Net win</Term></th>
                    <th><Term>Net avg R</Term></th>
                  </>
                )}
                <th>Note</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.setup}-${row.horizon}`}>
                  <td title={row.name}>{row.setup}</td>
                  <td>{row.horizon} <span className="hint">{row.ktype}</span></td>
                  <td>{row.levels}</td>
                  <td>{row.entered}</td>
                  <td>{pct(row.win_rate)}</td>
                  <td>{pct(row.win_rate_lb)}</td>
                  <td className={tone(row.avg_r)}>{r(row.avg_r)}</td>
                  {showNet && (
                    <>
                      <td>{pct(row.win_rate_net)}</td>
                      {/* The column the whole screen exists for: a setup that
                          looks positive gross and negative net. */}
                      <td className={tone(row.avg_r_net)}>{r(row.avg_r_net)}</td>
                    </>
                  )}
                  <td className="hint">{row.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {job?.status === "done" && (
        <p className="hint">
          {rows.length} combination{rows.length === 1 ? "" : "s"} in {job.elapsed}s. Not saved —
          the probability sweep's database stays the measured record.
        </p>
      )}
    </div>
  );
}

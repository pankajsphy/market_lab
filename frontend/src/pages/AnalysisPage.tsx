import { useCallback, useEffect, useMemo, useState } from "react";
import BacktestPanel from "../components/BacktestPanel";
import Term from "../components/Term";
import ClaudeChat from "../components/ClaudeChat";
import ResearchNotes from "../components/ResearchNotes";
import TickerBrief from "../components/TickerBrief";
import ShortInterest from "../components/ShortInterest";
import WaveEntries from "../components/WaveEntries";
import WordCloud from "../components/WordCloud";
import {
  fetchMoomooAccount,
  fetchMoomooHealth,
  fetchMoomooPositions,
  fetchOrderBook,
  fetchSkills,
  fetchSnapshot,
  runSkill,
} from "../api";
import type {
  BacktestResult,
  MoomooAccount,
  MoomooHealth,
  MoomooPosition,
  OrderBook,
  SkillInfo,
  SkillRunRequest,
  Snapshot,
  TickerAnalysisResult,
} from "../types";
import { useDocumentTitle } from "../useDocumentTitle";

// The two halves of this page answer different questions and fail
// independently: "what does the model say about a ticker" (skills, computed
// locally from yfinance/broker bars) and "what does my broker say right now"
// (OpenD). Either can be broken while the other works, so neither shares an
// error slot with the other.
type Panel = "skills" | "live" | "claude" | "backtest";

function num(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined || Number.isNaN(value)
    ? "--"
    : value.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function pct(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined ? "--" : `${(value * 100).toFixed(digits)}%`;
}

function signClass(value: number | null | undefined): string {
  if (value === null || value === undefined) return "";
  return value > 0 ? "gain-positive" : value < 0 ? "gain-negative" : "";
}

export default function AnalysisPage() {
  const [panel, setPanel] = useState<Panel>("skills");
  // Bumped when a research turn finishes so the cached-research list
  // reloads: the backend has just written the answer to it.
  const [researchSaved, setResearchSaved] = useState(0);

  // ---- skills
  const [skills, setSkills] = useState<SkillInfo[]>([]);
  const [skillId, setSkillId] = useState("ticker-analysis");
  const [ticker, setTicker] = useState("");
  const [setup, setSetup] = useState("fair_value_gap");

  // The page name, plus the ticker it is about. Not a chart, so the page name
  // leads -- but two Analysis tabs on different names are otherwise identical,
  // which is the problem this is here to solve.
  useDocumentTitle(ticker.trim() ? `Analysis · ${ticker.trim().toUpperCase()}` : "Analysis");
  const [horizon, setHorizon] = useState("swing");
  const [exitRule, setExitRule] = useState("fixed");
  const [stopAtr, setStopAtr] = useState(1);
  const [targetAtr, setTargetAtr] = useState(1);
  const [balance, setBalance] = useState<string>("");
  const [optimize, setOptimize] = useState(false);
  const [compareHorizons, setCompareHorizons] = useState(false);
  const [noSentiment, setNoSentiment] = useState(false);
  const [running, setRunning] = useState(false);
  const [skillError, setSkillError] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [analysis, setAnalysis] = useState<TickerAnalysisResult | null>(null);
  const [backtest, setBacktest] = useState<BacktestResult | null>(null);

  // ---- live broker
  const [health, setHealth] = useState<MoomooHealth | null>(null);
  const [account, setAccount] = useState<MoomooAccount | null>(null);
  const [positions, setPositions] = useState<MoomooPosition[]>([]);
  const [liveError, setLiveError] = useState<string | null>(null);
  const [depthCode, setDepthCode] = useState("US.AAPL");
  const [book, setBook] = useState<OrderBook | null>(null);
  const [bookError, setBookError] = useState<string | null>(null);
  const [snapCodes, setSnapCodes] = useState("US.AAPL,US.TSLA");
  const [snaps, setSnaps] = useState<Snapshot[]>([]);
  const [snapError, setSnapError] = useState<string | null>(null);

  useEffect(() => {
    fetchSkills().then(setSkills).catch((e: Error) => setSkillError(e.message));
  }, []);

  const active = useMemo(() => skills.find((s) => s.id === skillId), [skills, skillId]);

  const loadLive = useCallback(async () => {
    setLiveError(null);
    try {
      const h = await fetchMoomooHealth();
      setHealth(h);
      if (!h.connected) {
        setLiveError(h.error ?? "OpenD is not reachable.");
        return;
      }
      const [acc, pos] = await Promise.all([fetchMoomooAccount(), fetchMoomooPositions()]);
      setAccount(acc.account);
      setPositions(pos.positions);
    } catch (e) {
      setLiveError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    if (panel === "live" && health === null) void loadLive();
  }, [panel, health, loadLive]);

  async function run() {
    const symbol = ticker.trim().toUpperCase();
    if (!symbol) {
      setSkillError("Enter a ticker first.");
      return;
    }
    setRunning(true);
    setSkillError(null);
    setWarnings([]);
    setAnalysis(null);
    setBacktest(null);

    const req: SkillRunRequest = { skill: skillId, ticker: symbol, no_sentiment: noSentiment };
    if (skillId === "setup-backtest") {
      Object.assign(req, {
        setup,
        horizon,
        exit_rule: exitRule,
        stop_atr: stopAtr,
        target_atr: targetAtr,
        risk_pct: 1,
        optimize,
        compare_horizons: compareHorizons,
        account_balance: balance.trim() === "" ? null : Number(balance),
      });
    }

    try {
      if (skillId === "ticker-analysis") {
        const res = await runSkill<TickerAnalysisResult>(req);
        setAnalysis(res.result);
        setWarnings(res.warnings);
      } else {
        const res = await runSkill<BacktestResult>(req);
        setBacktest(res.result);
        setWarnings(res.warnings);
      }
    } catch (e) {
      setSkillError((e as Error).message);
    } finally {
      setRunning(false);
    }
  }

  async function loadBook() {
    setBookError(null);
    setBook(null);
    try {
      setBook(await fetchOrderBook(depthCode.trim(), 10));
    } catch (e) {
      setBookError((e as Error).message);
    }
  }

  async function loadSnaps() {
    setSnapError(null);
    setSnaps([]);
    try {
      setSnaps(await fetchSnapshot(snapCodes.split(",").map((c) => c.trim()).filter(Boolean)));
    } catch (e) {
      setSnapError((e as Error).message);
    }
  }

  return (
    <div className="analysis-page">
      <div className="panel-switch">
        <button className={panel === "skills" ? "active" : ""} onClick={() => setPanel("skills")}>
          Run analysis
        </button>
        <button className={panel === "live" ? "active" : ""} onClick={() => setPanel("live")}>
          Live broker
        </button>
        <button className={panel === "backtest" ? "active" : ""} onClick={() => setPanel("backtest")}>
          Backtesting
        </button>
        <button className={panel === "claude" ? "active" : ""} onClick={() => setPanel("claude")}>
          Ask Claude
        </button>
      </div>

      {panel === "skills" && (
        <>
          <div className="skill-controls">
            <label>
              Skill
              <select value={skillId} onChange={(e) => setSkillId(e.target.value)}>
                {skills.map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </label>

            <label>
              Ticker
              <input
                value={ticker}
                placeholder="AAPL"
                onChange={(e) => setTicker(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !running) void run(); }}
              />
            </label>

            {skillId === "setup-backtest" && (
              <>
                <label>
                  Setup
                  <select value={setup} onChange={(e) => setSetup(e.target.value)}>
                    {(active?.setups ?? []).map((s) => (
                      <option key={s} value={s}>{s.replace(/_/g, " ")}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Horizon
                  <select value={horizon} onChange={(e) => setHorizon(e.target.value)}>
                    {Object.entries(active?.horizons ?? {}).map(([key, h]) => (
                      <option key={key} value={key}>{key} ({h.ktype})</option>
                    ))}
                  </select>
                </label>
                <label>
                  Exit rule
                  <select value={exitRule} onChange={(e) => setExitRule(e.target.value)}>
                    {(active?.exit_rules ?? []).map((r) => (
                      <option key={r} value={r}>{r}</option>
                    ))}
                  </select>
                </label>
                <label>
                  Stop ATR
                  <input type="number" step="0.1" min="0.1" value={stopAtr}
                         onChange={(e) => setStopAtr(Number(e.target.value))} />
                </label>
                <label>
                  Target ATR
                  <input type="number" step="0.1" min="0.1" value={targetAtr}
                         onChange={(e) => setTargetAtr(Number(e.target.value))} />
                </label>
                <label>
                  Balance
                  <input type="number" placeholder="sizing off" value={balance}
                         onChange={(e) => setBalance(e.target.value)} />
                </label>
                <label className="check">
                  <input type="checkbox" checked={optimize}
                         onChange={(e) => setOptimize(e.target.checked)} />
                  Sweep exits
                </label>
                <label className="check">
                  <input type="checkbox" checked={compareHorizons}
                         onChange={(e) => setCompareHorizons(e.target.checked)} />
                  All horizons
                </label>
              </>
            )}

            <label className="check">
              <input type="checkbox" checked={noSentiment}
                     onChange={(e) => setNoSentiment(e.target.checked)} />
              Skip sentiment
            </label>

            <button className="run-btn" onClick={() => void run()} disabled={running}>
              {running ? "Running..." : "Run"}
            </button>
          </div>

          {active && <p className="skill-blurb">{active.description}</p>}
          {running && (
            <p className="hint">
              Running the skill's script. A ticker analysis walks four timeframes and backtests
              every setup in the registry, so this can take a couple of minutes on a cold cache.
            </p>
          )}
          {skillError && <p className="error">{skillError}</p>}
          {warnings.length > 0 && (
            <details className="warnings">
              <summary>{warnings.length} warning(s) from the run</summary>
              <pre>{warnings.join("\n")}</pre>
            </details>
          )}

          {analysis && <TickerAnalysisView data={analysis} />}
          {backtest && <BacktestView data={backtest} />}
        </>
      )}

      {panel === "backtest" && (
        <BacktestPanel ticker={ticker} onTickerChange={setTicker} />
      )}

      {panel === "claude" && (
        <div className="claude-panel">
          {/* Its own ticker field. `.skill-controls` only renders on the Run
              analysis panel, so without this there is no way to set a ticker
              from here -- you'd ask with an empty one and get an answer about
              nothing. Same state, so the two panels stay in sync. */}
          <div className="claude-ticker">
            <label htmlFor="research-ticker">Ticker</label>
            <input
              id="research-ticker"
              value={ticker}
              placeholder="ZIP.AX"
              onChange={(e) => setTicker(e.target.value)}
            />
            {!ticker.trim() && (
              <span className="hint">needed — Claude gathers the ladder, edges and news for it</span>
            )}
          </div>
          <WordCloud symbol={ticker.trim().toUpperCase() || null} />
          {/* ASIC for ASX names, moomoo for US; renders nothing where
              neither feed reaches. */}
          <ShortInterest symbol={ticker.trim().toUpperCase() || null} />
          {/* Renders nothing when no zone is live -- an invalidated count is
              not worth a panel. */}
          <WaveEntries symbol={ticker.trim().toUpperCase() || null} />
          {/* Above the notes and the chat: a brief is the standing read the
              rest of the page argues with, and it saves into the same notes
              list rendered just below it. */}
          <TickerBrief
            symbol={ticker.trim().toUpperCase() || null}
            onSaved={() => setResearchSaved((n) => n + 1)}
          />
          <ResearchNotes
            symbol={ticker.trim().toUpperCase() || null}
            refreshKey={researchSaved}
          />
          {/* Reuses the ticker already typed for a skill run, so asking about
              what you just analysed needs no retyping. */}
          <ClaudeChat
            mode="research"
            onTurnFinished={() => setResearchSaved((n) => n + 1)}
            scope={`analysis.${ticker.trim().toUpperCase() || "none"}`}
            symbol={ticker.trim().toUpperCase() || null}
            placeholder="Ask about this ticker…"
            contextLabel={
              ticker.trim()
                ? `research on ${ticker.trim().toUpperCase()}`
                : "no ticker set \u2014 type one above"
            }
          />
        </div>
      )}

      {panel === "live" && (
        <div className="live-panel">
          <div className="live-header">
            <button onClick={() => void loadLive()}>Refresh</button>
            {health && (
              <span className={health.connected ? "ok" : "bad"}>
                {health.connected
                  ? `OpenD ${health.host} · ${health.security_firm} · ${health.trd_market}`
                  : `OpenD unreachable at ${health.host}`}
              </span>
            )}
          </div>
          {liveError && <p className="error">{liveError}</p>}

          {account && (
            <div className="acct-strip">
              <span>Total <b>{num(account.total_assets)}</b></span>
              <span>Cash <b>{num(account.cash)}</b></span>
              <span>Market value <b>{num(account.market_val)}</b></span>
              <span>Currency <b>{account.currency ?? "--"}</b></span>
            </div>
          )}

          {positions.length > 0 && (
            <table className="data-table">
              <thead>
                <tr>
                  <th>Code</th><th>Name</th><th className="r">Qty</th><th className="r">Cost</th>
                  <th className="r">Avg cost</th><th className="r">Last</th><th className="r">Value</th>
                  <th className="r">P/L</th><th className="r">P/L %</th><th className="r">Realised</th>
                  <th>Ccy</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((p) => (
                  <tr key={p.code}>
                    <td>{p.code}</td>
                    <td>{p.stock_name}</td>
                    <td className="r">{num(p.qty, 0)}</td>
                    <td className="r">{num(p.cost_price, 4)}</td>
                    <td className="r">{num(p.average_cost, 4)}</td>
                    <td className="r">{num(p.nominal_price, 3)}</td>
                    <td className="r">{num(p.market_val)}</td>
                    <td className={`r ${signClass(p.pl_val)}`}>{num(p.pl_val)}</td>
                    <td className={`r ${signClass(p.pl_ratio)}`}>{num(p.pl_ratio)}%</td>
                    <td className={`r ${signClass(p.realized_pl)}`}>{num(p.realized_pl)}</td>
                    <td>{p.currency}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <div className="live-split">
            <section>
              <h3>Order book</h3>
              <div className="inline-form">
                <input value={depthCode} onChange={(e) => setDepthCode(e.target.value)}
                       placeholder="US.AAPL" />
                <button onClick={() => void loadBook()}>Load</button>
              </div>
              {bookError && (
                <p className="error">
                  {bookError}
                  {/US|HK/.test(depthCode) ? "" : " Depth needs a quote entitlement for that market; this gateway has US/HK only."}
                </p>
              )}
              {book && (
                <table className="data-table depth">
                  <thead>
                    <tr><th className="r">Bid</th><th className="r">Size</th>
                        <th className="r">Ask</th><th className="r">Size</th></tr>
                  </thead>
                  <tbody>
                    {Array.from({ length: Math.max(book.bids.length, book.asks.length) }).map((_, i) => (
                      <tr key={i}>
                        <td className="r gain-positive">{book.bids[i] ? num(book.bids[i].price, 3) : ""}</td>
                        <td className="r">{book.bids[i] ? num(book.bids[i].volume, 0) : ""}</td>
                        <td className="r gain-negative">{book.asks[i] ? num(book.asks[i].price, 3) : ""}</td>
                        <td className="r">{book.asks[i] ? num(book.asks[i].volume, 0) : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <section>
              <h3>Snapshot</h3>
              <div className="inline-form">
                <input value={snapCodes} onChange={(e) => setSnapCodes(e.target.value)}
                       placeholder="US.AAPL,US.TSLA" />
                <button onClick={() => void loadSnaps()}>Load</button>
              </div>
              {snapError && <p className="error">{snapError}</p>}
              {snaps.length > 0 && (
                <table className="data-table">
                  <thead>
                    <tr><th>Code</th><th className="r">Last</th><th className="r">Chg %</th>
                        <th className="r">Volume</th><th className="r">P/E</th><th className="r">52w</th></tr>
                  </thead>
                  <tbody>
                    {snaps.map((s) => (
                      <tr key={s.code}>
                        <td>{s.code}</td>
                        <td className="r">{num(s.last_price)}</td>
                        <td className={`r ${signClass(s.change_pct)}`}>{num(s.change_pct)}</td>
                        <td className="r">{num(s.volume, 0)}</td>
                        <td className="r">{num(s.pe_ratio)}</td>
                        <td className="r">{num(s.lowest52weeks_price)}–{num(s.highest52weeks_price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
          </div>
        </div>
      )}
    </div>
  );
}

function TickerAnalysisView({ data }: { data: TickerAnalysisResult }) {
  return (
    <div className="result">
      <h2>{data.ticker} — timeframe ladder</h2>
      <table className="data-table">
        <thead>
          <tr>
            <th>TF</th><th className="r">Bars</th><th>Last bar</th><th className="r">Close</th>
            <th>Trend</th><th>Matrix</th><th>EMA stack</th><th className="r">RSI</th>
            <th className="r">ATR %</th><th>Structure</th><th>Wave</th><th className="r">POC</th>
          </tr>
        </thead>
        <tbody>
          {data.timeframes.map((t) => (
            <tr key={t.ktype}>
              <td>{t.ktype}</td>
              {t.error ? (
                <td colSpan={11} className="error">{t.error}</td>
              ) : (
                <>
                  <td className="r">{t.bars}</td>
                  <td>{t.last_bar}</td>
                  <td className="r">{num(t.last_close, 4)}</td>
                  <td>{t.trend_bias}</td>
                  <td>{t.trend_matrix}</td>
                  <td>{t.ema_stack}</td>
                  <td className="r">{num(t.rsi14, 1)}</td>
                  <td className="r">{num(t.atr_pct, 2)}</td>
                  <td>{t.structure_events}</td>
                  <td>{t.wave ?? "--"}</td>
                  <td className="r">{num(t.volume_profile?.poc, 3)}</td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Setups — backtested on {data.ticker}'s own history (daily)</h2>
      <table className="data-table">
        <thead>
          <tr>
            <th>Setup</th><th className="r">Levels</th><th className="r">Filled</th>
            <th className="r">Unfilled</th><th className="r">Win</th><th className="r">Avg R</th>
            <th className="r">Total R</th><th>Note</th>
          </tr>
        </thead>
        <tbody>
          {data.setups.map((s) => (
            <tr key={s.setup}>
              <td>{s.setup.replace(/_/g, " ")}</td>
              <td className="r">{s.historical_levels}</td>
              <td className="r">{s.entered}</td>
              <td className="r">{s.no_entry}</td>
              <td className="r">{pct(s.win_rate, 1)}</td>
              <td className={`r ${signClass(s.avg_r)}`}>{num(s.avg_r)}</td>
              <td className={`r ${signClass(s.total_r)}`}>{num(s.total_r)}</td>
              <td className="note">{s.note}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="caveat">
        Hit rates are what each setup did on this ticker over the window above — historical, not
        predictive, and not a claim about the setup in general.
      </p>

      {data.live_levels.length > 0 && (
        <>
          <h2>Levels live right now</h2>
          <table className="data-table">
            <thead>
              <tr>
                <th>Setup</th><th>Dir</th><th className="r">Entry</th><th className="r">Stop</th>
                <th className="r">Target</th><th>Detected</th><th className="r">Distance</th>
              </tr>
            </thead>
            <tbody>
              {data.live_levels.map((lv, i) => (
                <tr key={`${lv.setup}-${i}`}>
                  <td>{lv.setup.replace(/_/g, " ")}</td>
                  <td>{lv.direction}</td>
                  <td className="r">{num(lv.entry, 4)}</td>
                  <td className="r">{num(lv.stop, 4)}</td>
                  <td className="r">{num(lv.target, 4)}</td>
                  <td>{lv.detected}</td>
                  <td className="r">{num(lv.distance_pct)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

function BacktestView({ data }: { data: BacktestResult }) {
  const m = data.measurement;
  // The Wilson lower bound is the number that matters on a small sample: it
  // is the floor the win rate is consistent with, not the point estimate.
  return (
    <div className="result">
      <h2>
        {data.ticker} — {data.setup.replace(/_/g, " ")} ({data.horizon.key}, {data.horizon.ktype})
      </h2>
      <div className="metric-grid">
        <Metric label="Levels" value={String(m.levels)} />
        <Metric label="Filled" value={String(m.entered)} />
        <Metric label="Never filled" value={String(m.no_entry)} />
        <Metric label="Win rate" value={pct(m.win_rate, 1)} />
        <Metric label="Wilson LB" value={pct(m.win_rate_lb, 1)} />
        <Metric label="Avg R" value={num(m.avg_r)} tone={m.avg_r} />
        <Metric label="Total R" value={num(m.total_r)} tone={m.total_r} />
        <Metric label="Max DD (R)" value={num(m.max_dd_r)} />
        <Metric label="Planned R:R" value={num(m.planned_rrr)} />
        <Metric label="Wins / losses" value={`${m.wins} / ${m.losses}`} />
        <Metric label="Timeouts" value={String(m.timeouts)} />
        <Metric label="Bars / sessions" value={`${m.bars} / ${m.sessions}`} />
      </div>
      {m.note && <p className="caveat">{m.note}</p>}

      {data.pending.length > 0 ? (
        <>
          <h3>Live levels — priced now</h3>
          <table className="data-table">
            <thead>
              <tr>
                <th>Dir</th><th className="r">Entry</th><th className="r">Stop</th>
                <th className="r">Target</th><th className="r">Catastrophic</th>
                <th className="r">R:R</th><th className="r">Shares</th>
                <th>Detected</th><th className="r">Distance</th>
              </tr>
            </thead>
            <tbody>
              {data.pending.map((p, i) => (
                <tr key={i}>
                  <td>{p.direction}</td>
                  <td className="r">{num(p.entry, 4)}</td>
                  <td className="r">{num(p.stop, 4)}</td>
                  <td className="r">{num(p.target, 4)}</td>
                  <td className="r">{num(p.catastrophic, 4)}</td>
                  <td className="r">{num(p.rrr)}</td>
                  <td className="r">{p.shares === null ? "set balance" : num(p.shares, 0)}</td>
                  <td>{p.detected}</td>
                  <td className="r">{num(p.distance_pct)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : (
        <p className="hint">No unfilled levels from this setup right now.</p>
      )}

      {data.optimize.length > 0 && (
        <>
          <h3>Exit-rule / multiple sweep</h3>
          <RecordTable rows={data.optimize} />
        </>
      )}
      {data.compare_horizons.length > 0 && (
        <>
          <h3>Same setup across horizons</h3>
          <RecordTable rows={data.compare_horizons} />
        </>
      )}
    </div>
  );
}

function Metric({ label, value, hint, tone }: {
  label: string; value: string; hint?: string; tone?: number | null;
}) {
  return (
    <div className="metric">
      {/* `Term` falls back to plain text when the glossary has no entry, so a
          tile without a definition shows no affordance rather than a dead one. */}
      <span className="metric-label"><Term hint={hint}>{label}</Term></span>
      <span className={`metric-value ${signClass(tone)}`}>{value}</span>
    </div>
  );
}

/** Generic table for the sweep grids, whose columns come from the script
 *  rather than being known here. */
function RecordTable({ rows }: { rows: Record<string, unknown>[] }) {
  const cols = Object.keys(rows[0] ?? {});
  return (
    <table className="data-table">
      <thead>
        <tr>{cols.map((c) => <th key={c} className="r">{c.replace(/_/g, " ")}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i}>
            {cols.map((c) => {
              const v = row[c];
              return (
                <td key={c} className="r">
                  {typeof v === "number" ? num(v) : v === null || v === undefined ? "--" : String(v)}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

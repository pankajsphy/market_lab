import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  deleteSwingPlan, fetchSwingHistory, fetchSwingJob, fetchSwingPlan, fetchSwingPlans, refreshSwingPlans,
} from "../api";
import ClaudeChat from "../components/ClaudeChat";
import Markdown from "../components/Markdown";
import { Badge, EmptyState, Page, PageHeader, QuietNote } from "../components/ui/primitives";
import { relative } from "./tasks/api";
import type { SwingBand, SwingJob, SwingPlan, SwingPlanSummary, SwingProfile } from "../types";
import { useDocumentTitle } from "../useDocumentTitle";

// The daily swing plan for each ticker: the level table, a pullback setup and
// a breakout setup with their stop and target zones, and the caveats.
//
// Plans are written after each close by the `swing_plans` task and on demand
// by Refresh. Every number in a plan was measured by market_lab first
// (core/swing_profile.py) and is shown beside the prose in "What the plan was
// written from", so a level in the text can be checked against where it came
// from without leaving the page.
//
// A plan is a snapshot of one session. The list marks a plan whose levels are
// more than a day old, because yesterday's stop zone is not today's.

/** Starter questions for the chat under a plan. They fill the box, not send it. */
const CHAT_STARTERS = [
  "Where does it stand against the plan right now?",
  "It's at ",
  "What should I watch into the close?",
  "Has either setup triggered today?",
];

/** Older than this, a plan describes a session before the latest one. */
const STALE_HOURS = 26;

const isStale = (p: SwingPlanSummary) => Date.now() - new Date(p.written_at).getTime() > STALE_HOURS * 3_600_000;

function shares(v: number | null): string {
  if (v == null) return "—";
  return v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : `${(v / 1e3).toFixed(0)}k`;
}

function JobLine({ job }: { job: SwingJob }) {
  if (!job.running && !job.done.length && !job.failed.length) return null;
  return (
    <div className="swing-job" role="status">
      {job.running ? (
        <>
          <span className="swing-pulse" aria-hidden="true" />
          Writing {job.current ?? "…"}
          {job.queue.length > 0 && <> · {job.queue.length} queued</>}
        </>
      ) : (
        <>Last refresh finished {relative(job.finished_at)}</>
      )}
      {job.done.length > 0 && <> · {job.done.length} written</>}
      {job.failed.length > 0 && (
        <span className="swing-job-failed" title={job.failed.map((f) => `${f.symbol}: ${f.error}`).join("\n")}>
          {" "}· {job.failed.length} failed ({job.failed.map((f) => f.symbol).join(", ")})
        </span>
      )}
    </div>
  );
}

function BandRow({ band, d }: { band: SwingBand; d: number }) {
  const price = band.low === band.high ? band.low.toFixed(d) : `${band.low.toFixed(d)}–${band.high.toFixed(d)}`;
  return (
    <tr className={`swing-band ${band.side}`}>
      <td className="num">{price}</td>
      <td className="num">{band.distance_atr == null ? "—" : `${band.distance_atr > 0 ? "+" : ""}${band.distance_atr.toFixed(1)}`}</td>
      <td>{band.sources.join("; ")}</td>
    </tr>
  );
}

/** The measured numbers the plan was handed, so its prose can be checked. */
function Measured({ p }: { p: SwingProfile }) {
  const d = p.decimals ?? 2;
  const slopeMark = (s: string) => (s === "rising" ? "↗" : s === "falling" ? "↘" : "→");
  const streak = p.streak === 0 ? "unchanged" : `${Math.abs(p.streak)} ${p.streak > 0 ? "up" : "down"} close${Math.abs(p.streak) === 1 ? "" : "s"}`;
  return (
    <aside className="swing-measured" aria-label="What the plan was written from">
      <h2>What the plan was written from</h2>
      <p className="hint">Daily bars through {p.session}. Measured by market_lab, not by the model.</p>

      <dl className="swing-stats">
        <div><dt>Close</dt><dd>{p.price.toFixed(d)} <span className={p.change_pct >= 0 ? "up" : "down"}>{p.change_pct >= 0 ? "+" : ""}{p.change_pct.toFixed(2)}%</span></dd></div>
        <div><dt>ATR 14</dt><dd>{p.atr.toFixed(d)} <span className="hint">{p.atr_pct}%</span></dd></div>
        <div><dt>Gap &gt; ½ ATR</dt><dd>{p.gap_share == null ? "—" : `${Math.round(p.gap_share * 100)}%`} <span className="hint">of sessions</span></dd></div>
        <div><dt>Beta, 1y</dt><dd>{p.beta ?? "—"}</dd></div>
        <div><dt>RSI 14</dt><dd>{p.rsi}</dd></div>
        <div><dt>MACD hist</dt><dd>{p.macd.sign ?? "—"}{p.macd.sessions_since_flip != null && <span className="hint"> {p.macd.sessions_since_flip}d</span>}</dd></div>
        <div><dt>Volume</dt><dd>{shares(p.volume.last)} <span className="hint">×{p.volume.ratio20 ?? "—"} of 20d</span></dd></div>
        <div><dt>Streak</dt><dd>{streak}</dd></div>
        <div><dt>52w range</dt><dd>{p.range_52w.position_pct ?? "—"}% <span className="hint">{p.range_52w.low.toFixed(d)}–{p.range_52w.high.toFixed(d)}</span></dd></div>
      </dl>

      <h3>Level ladder</h3>
      <div className="md-table-wrap">
        <table className="swing-ladder">
          <thead><tr><th>Band</th><th title="Distance from the close in ATRs">ATR</th><th>Made of</th></tr></thead>
          <tbody>
            {[...p.ladder.above].reverse().map((b) => <BandRow key={`a${b.low}`} band={b} d={d} />)}
            {p.ladder.at.map((b) => <BandRow key={`p${b.low}`} band={b} d={d} />)}
            <tr className="swing-band last"><td className="num">{p.price.toFixed(d)}</td><td className="num">0.0</td><td>last close</td></tr>
            {p.ladder.below.map((b) => <BandRow key={`b${b.low}`} band={b} d={d} />)}
          </tbody>
        </table>
      </div>

      <h3>Moving averages</h3>
      <table className="swing-mas">
        <tbody>
          {Object.entries(p.mas).filter(([, m]) => m.value != null).map(([w, m]) => (
            <tr key={w}>
              <th scope="row">{w}-day</th>
              <td className="num">{m.value!.toFixed(d)}</td>
              <td className={m.slope === "rising" ? "up" : m.slope === "falling" ? "down" : ""}>
                {slopeMark(m.slope)} {m.slope_pct != null ? `${m.slope_pct > 0 ? "+" : ""}${m.slope_pct}%` : ""}
              </td>
              <td className="hint">price {m.above ? "above" : "below"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="hint">Slope is the change over the last ten sessions.</p>
    </aside>
  );
}

export default function SwingPlansPage() {
  const [params, setParams] = useSearchParams();
  const [plans, setPlans] = useState<SwingPlanSummary[]>([]);
  const [universe, setUniverse] = useState<string[]>([]);
  const [job, setJob] = useState<SwingJob | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  // Keyed by what they were fetched for, so a stale answer is never shown for a new selection.
  const [loaded, setLoaded] = useState<{ id: number; plan: SwingPlan | null; error: string | null } | null>(null);
  const [historyFor, setHistoryFor] = useState<{ symbol: string; plans: SwingPlanSummary[] } | null>(null);
  const [draft, setDraft] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const doneCount = useRef(0);

  const loadList = useCallback(async () => {
    try {
      const data = await fetchSwingPlans();
      setPlans(data.plans);
      setUniverse(data.universe);
      setJob(data.job);
      setListError(null);
    } catch (e) {
      setListError((e as Error).message);
    }
  }, []);

  useEffect(() => { void loadList(); }, [loadList]);

  const tickers = useMemo(() => {
    const out = [...universe];
    for (const p of plans) if (!out.includes(p.symbol)) out.push(p.symbol);
    return out;
  }, [plans, universe]);
  const latestBySymbol = useMemo(() => new Map(plans.map((p) => [p.symbol, p])), [plans]);

  const symbol = params.get("symbol")?.toUpperCase() ?? tickers.find((t) => latestBySymbol.has(t)) ?? tickers[0] ?? null;
  const requestedId = Number(params.get("plan")) || null;
  const planId = requestedId ?? (symbol ? latestBySymbol.get(symbol)?.id ?? null : null);
  useDocumentTitle(symbol ? `${symbol} swing plan` : "Swing plans");

  useEffect(() => {
    if (!planId) return;
    let active = true;
    fetchSwingPlan(planId).then((p) => { if (active) setLoaded({ id: planId, plan: p, error: null }); })
      .catch((e: Error) => { if (active) setLoaded({ id: planId, plan: null, error: e.message }); });
    return () => { active = false; };
  }, [planId]);
  const current = loaded && loaded.id === planId ? loaded : null;
  const plan = current?.plan ?? null;
  const planError = current?.error ?? null;

  useEffect(() => {
    if (!symbol) return;
    let active = true;
    fetchSwingHistory(symbol).then((h) => { if (active) setHistoryFor({ symbol, plans: h.plans }); })
      .catch(() => { if (active) setHistoryFor({ symbol, plans: [] }); });
    return () => { active = false; };
  }, [symbol, plans]);
  const history = historyFor?.symbol === symbol ? historyFor.plans : [];

  // While a refresh runs, poll it; each finished plan reloads the list so it
  // appears as soon as it is written rather than when the batch ends.
  const running = job?.running ?? false;
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(async () => {
      try {
        const next = await fetchSwingJob();
        setJob(next);
        const finished = next.done.length + next.failed.length;
        if (finished !== doneCount.current || !next.running) {
          doneCount.current = finished;
          void loadList();
        }
      } catch { /* the next tick retries */ }
    }, 3000);
    return () => window.clearInterval(timer);
  }, [running, loadList]);

  const select = (s: string) => setParams({ symbol: s });

  const refresh = async (symbols?: string[]) => {
    setActionError(null);
    try {
      const next = await refreshSwingPlans(symbols);
      doneCount.current = next.done.length + next.failed.length;
      setJob(next);
    } catch (e) {
      setActionError((e as Error).message);
    }
  };

  const addTicker = (e: React.FormEvent) => {
    e.preventDefault();
    const s = draft.trim().toUpperCase();
    if (!s) return;
    setDraft("");
    select(s);
    void refresh([s]);
  };

  const remove = async () => {
    if (!plan || !window.confirm(`Delete the ${plan.symbol} plan for ${plan.session}?`)) return;
    try {
      await deleteSwingPlan(plan.id);
      setParams({ symbol: plan.symbol });
      await loadList();
    } catch (e) {
      setActionError((e as Error).message);
    }
  };

  const busyWith = (s: string) => job?.running && (job.current === s || job.queue.includes(s));
  const latest = symbol ? latestBySymbol.get(symbol) : undefined;

  return (
    <Page>
      <PageHeader
        eyebrow="Research"
        title="Swing plans"
        subtitle="Levels, volatility and two standard setups per ticker, rewritten after each close from levels market_lab measured."
        actions={
          <div className="swing-actions">
            <form onSubmit={addTicker} className="swing-add">
              <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Ticker, e.g. PLS.AX"
                     aria-label="Write a plan for a ticker" spellCheck={false} />
              <button type="submit" className="btn" disabled={!draft.trim()}>Write plan</button>
            </form>
            <button type="button" className="btn primary" onClick={() => void refresh()}
                    title={`Rewrite plans for: ${universe.join(", ") || "held positions"}`}>
              Refresh all
            </button>
          </div>
        }
      />
      {job && <JobLine job={job} />}
      {actionError && <p className="error">{actionError}</p>}
      {listError && <p className="error">{listError}</p>}

      <div className="swing-grid">
        <nav className="swing-list" aria-label="Tickers">
          {tickers.length === 0 && <p className="hint">No tickers yet. Write a plan for one above.</p>}
          {tickers.map((t) => {
            const p = latestBySymbol.get(t);
            return (
              <button key={t} type="button" className={`swing-item${t === symbol ? " active" : ""}`}
                      onClick={() => select(t)} aria-current={t === symbol ? "page" : undefined}>
                <span className="swing-item-head">
                  <strong>{t}</strong>
                  {busyWith(t) ? <Badge tone="info">writing</Badge>
                    : !p ? <Badge>no plan</Badge>
                      : isStale(p) ? <Badge tone="warn">{p.session}</Badge>
                        : <Badge tone="good">{p.session}</Badge>}
                </span>
                {p && <span className="swing-item-title">{p.title.replace(/^[^|]*\|\s*/, "")}</span>}
              </button>
            );
          })}
        </nav>

        <main className="swing-main">
          {!symbol ? (
            <EmptyState title="No plans yet">
              <p>Press <strong>Refresh all</strong> to write plans for your held positions, or write one for any ticker above.</p>
            </EmptyState>
          ) : !planId ? (
            <EmptyState title={`No plan for ${symbol} yet`}>
              <p>Writing one measures its levels and asks Claude to lay out the setups. It takes about a minute.</p>
              <button type="button" className="btn primary" disabled={!!busyWith(symbol)} onClick={() => void refresh([symbol])}>
                {busyWith(symbol) ? "Writing…" : `Write the ${symbol} plan`}
              </button>
            </EmptyState>
          ) : planError ? (
            <p className="error">{planError}</p>
          ) : !plan ? (
            <p className="hint">Loading plan…</p>
          ) : (
            <>
              <div className="swing-plan-head">
                <div>
                  <span className="hint">
                    Levels from the {plan.session} session · written {relative(plan.written_at)}
                    {plan.price != null && <> at {plan.price.toFixed(plan.profile.decimals ?? 2)}</>}
                  </span>
                  {latest && plan.id !== latest.id && <Badge tone="warn">older plan</Badge>}
                </div>
                <div className="swing-plan-tools">
                  {history.length > 1 && (
                    <select aria-label="Earlier plans" value={plan.id}
                            onChange={(e) => setParams({ symbol: plan.symbol, plan: e.target.value })}>
                      {history.map((h) => <option key={h.id} value={h.id}>{h.session} · {new Date(h.written_at).toLocaleString()}</option>)}
                    </select>
                  )}
                  <button type="button" className="btn small" disabled={!!busyWith(plan.symbol)}
                          onClick={() => void refresh([plan.symbol])}>
                    {busyWith(plan.symbol) ? "Writing…" : "Refresh"}
                  </button>
                  <button type="button" className="btn small text" onClick={() => void remove()}>Delete</button>
                </div>
              </div>
              <div className="swing-body">
                <article className="swing-text"><Markdown>{plan.text}</Markdown></article>
                <Measured p={plan.profile} />
              </div>
              <section className="swing-chat" aria-labelledby="swing-chat-title">
                <h2 id="swing-chat-title">Ask about this plan</h2>
                <ClaudeChat
                  mode="swing_chat"
                  scope={`swing:${plan.id}`}
                  symbol={plan.symbol}
                  planId={plan.id}
                  contextLabel={`${plan.symbol} · plan from the ${plan.session} session`}
                  placeholder="What is price doing? e.g. “it fell to 2.31 but now 2.36”"
                  suggestions={CHAT_STARTERS}
                  emptyHint={
                    "Ask what a move means for this plan while it happens. Each question is sent with the plan, " +
                    "the exchange's clock and session phase, today's range, VWAP and volume against the same time " +
                    "on earlier days, where price sits on the plan's levels, and your holding. ASX intraday data " +
                    "is about 20 minutes late, so type the price you're seeing — Claude treats it as the latest."
                  }
                />
              </section>
              <QuietNote>
                The plan describes how this structure is commonly traded; it is not advice. Levels and ATR are
                measured from daily bars, and the setups are standard patterns unless the plan names a measured edge.
              </QuietNote>
            </>
          )}
        </main>
      </div>
    </Page>
  );
}

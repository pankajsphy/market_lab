import { useCallback, useEffect, useRef, useState } from "react";
import { askClaude, fetchClaudeStatus } from "../api";
import { useClaudeConversation } from "../useClaudeConversation";
import Markdown from "./Markdown";
import type { ChatTurn, ClaudeStatus } from "../types";

interface Props {
  /** The chart being asked about. Null on the Analysis page until a ticker
   *  is typed -- the backend accepts a bare question without one. */
  symbol?: string | null;
  ktype?: string | null;
  lookbackDays?: number | null;
  indicators?: string[] | null;
  /** Shown above the input so it's obvious what Claude is looking at. */
  contextLabel?: string;
  placeholder?: string;
  /** Which conversation this is. Each chart keeps its own thread, so
   *  switching cards doesn't drop you mid-conversation about another
   *  symbol. Persisted across navigation and reloads. */
  scope: string;
  /** "chart" (default) asks about the chart on screen. "research" asks about
   *  the ticker -- the backend gathers the timeframe ladder, the measured
   *  setup edges and the news instead of one chart's digest. */
  mode?: "chart" | "research" | "swing_chat";
  /** "swing_chat": the plan the conversation is about. */
  planId?: number | null;
  /** Starter questions shown under the input. A click fills the box rather
   *  than sending, so a price can be typed in first. */
  suggestions?: string[];
  /** Replaces the default empty-state hint. */
  emptyHint?: string;
  /** Called once a turn finishes, successfully or not. The Analysis page uses
   *  it to reload the cached-research list, which the backend has just
   *  written to. */
  onTurnFinished?: () => void;
}

// Ask Claude about the chart on screen.
//
// The answer streams because a turn is 2s when Claude just answers and much
// longer when the backend is computing a chart digest first -- a panel that
// shows nothing for that long is indistinguishable from a broken one.
//
// Conversation state lives on the backend (one Claude Code subprocess per
// session id); this component only keeps the transcript for display and
// echoes the session id back so follow-ups land in the same conversation.
export default function ClaudeChat({
  symbol, ktype, lookbackDays, indicators, contextLabel, placeholder, scope,
  mode = "chart", planId, suggestions, emptyHint, onTurnFinished,
}: Props) {
  const [status, setStatus] = useState<ClaudeStatus | null>(null);
  const { turns, sessionId, setTurns, setSessionId, clear } = useClaudeConversation(scope);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    fetchClaudeStatus().then(setStatus).catch(() => setStatus(null));
  }, []);

  // Follow the conversation as it streams.
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns]);

  // A turn still streaming when the page was left was persisted mid-answer.
  // Mark it rather than leaving an empty bubble that looks like a bug.
  useEffect(() => {
    setTurns((prev) => {
      const last = prev[prev.length - 1];
      if (!last || last.role !== "claude" || last.text || last.durationMs !== undefined) return prev;
      return prev.map((t, i) =>
        i === prev.length - 1
          ? { ...t, text: "(interrupted — the answer was still streaming when you navigated away)", failed: true }
          : t,
      );
    });
    // Once, on mount: a turn streaming *now* is handled by `busy`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  // Research questions need a ticker to gather anything. Without one the
  // backend attaches no ladder, no sweep rows and no headlines, and the answer
  // is entirely about what is missing -- a wasted turn that reads like a bug.
  const needsTicker = mode === "research" && !symbol;

  const ask = useCallback(async () => {
    const text = question.trim();
    if (!text || busy || needsTicker) return;

    setQuestion("");
    setBusy(true);
    setTurns((prev) => [...prev, { role: "user", text }, { role: "claude", text: "", tools: [] }]);

    const controller = new AbortController();
    abortRef.current = controller;

    // Only the trailing Claude turn is mutated, so a long answer doesn't
    // rebuild the whole transcript on every chunk.
    const patch = (fn: (turn: ChatTurn) => ChatTurn) =>
      setTurns((prev) => prev.map((t, i) => (i === prev.length - 1 ? fn(t) : t)));

    try {
      await askClaude(
        {
          question: text,
          mode,
          session_id: sessionId,
          symbol: symbol ?? null,
          ktype: ktype ?? null,
          lookback_days: lookbackDays ?? null,
          indicators: indicators ?? null,
          plan_id: planId ?? null,
        },
        (event) => {
          if (event.type === "session") setSessionId(event.session_id);
          else if (event.type === "text") patch((t) => ({ ...t, text: t.text + event.text }));
          else if (event.type === "tool") patch((t) => ({ ...t, tools: [...(t.tools ?? []), event.name] }));
          else if (event.type === "error") patch((t) => ({ ...t, text: event.error, failed: true }));
          else if (event.type === "done") patch((t) => ({ ...t, durationMs: event.duration_ms }));
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        patch((t) => ({ ...t, text: (err as Error).message, failed: true }));
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
      onTurnFinished?.();
    }
    // `setTurns`/`setSessionId` are memoized on `scope`, so they must be
    // dependencies -- otherwise switching cards leaves this callback writing
    // into the previous chart's conversation.
  }, [question, busy, sessionId, symbol, ktype, lookbackDays, indicators, mode, planId, needsTicker, setTurns, setSessionId, onTurnFinished]);

  if (status && !status.available) {
    return (
      <p className="hint">
        The <code>claude</code> CLI isn't on PATH, so this panel can't run. Install Claude Code
        and restart the backend.
      </p>
    );
  }

  return (
    <div className="claude-chat">
      <div className="claude-context">
        {contextLabel && <span className="claude-target">{contextLabel}</span>}
        {status && (
          <span className="claude-meta">
            {status.model}
            {status.restricted && " \u00b7 read-only"}
          </span>
        )}
        {turns.length > 0 && (
          <button type="button" className="claude-clear" onClick={clear} disabled={busy}>
            Clear
          </button>
        )}
      </div>

      <div className="claude-transcript" ref={scrollRef}>
        {turns.length === 0 && (
          <p className="hint">
            {emptyHint ?? (mode === "research"
              ? "Ask about this ticker — “what's the structural read here?”, “do the timeframes agree?”, “which setup actually has an edge?”. Claude sees the daily/4h/1h/15min ladder, the break-and-retest chain (trendline break, the order block behind it, and whether it held), Elliott wave counts, SFP-at-liquidity combos, the daily volume profile, the setups measured on this name with their sample sizes, recent headlines and the word cloud."
              : "Ask about this chart — “what's the structure here?”, “which level matters most?”, “what would invalidate a long?”. Claude sees the measured trend, RSI/ATR, structure events and the ranked S/R zones for this chart.")}
          </p>
        )}
        {turns.map((turn, i) => (
          <div key={i} className={`claude-turn ${turn.role}${turn.failed ? " failed" : ""}`}>
            {turn.role === "claude" && (turn.tools?.length ?? 0) > 0 && (
              <div className="claude-tools">
                {[...new Set(turn.tools)].join(" · ")}
              </div>
            )}
            {/* A user's own question is shown verbatim -- rendering it as
                markdown would reformat what they typed. Claude's side is
                markdown, because the prompts now ask for headings, tables and
                numbered points and they would otherwise arrive as pipes and
                asterisks. A failed turn carries an error string, not
                markdown. */}
            <div className="claude-text">
              {turn.role === "claude" && turn.text && !turn.failed ? (
                <Markdown>{turn.text}</Markdown>
              ) : (
                turn.text || (turn.role === "claude" && busy && i === turns.length - 1
                  ? "thinking…"
                  : turn.text)
              )}
            </div>
            {turn.durationMs !== undefined && (
              <div className="claude-duration">{(turn.durationMs / 1000).toFixed(1)}s</div>
            )}
          </div>
        ))}
      </div>

      <div className="claude-input">
        <textarea
          ref={inputRef}
          value={question}
          placeholder={
            needsTicker
              ? "Set a ticker above first — Claude has nothing to look at without one"
              : (placeholder ?? "Ask about this chart…")
          }
          rows={2}
          disabled={busy || needsTicker}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            // Enter sends, shift+Enter is a newline -- the usual chat idiom.
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void ask();
            }
          }}
        />
        <button
          type="button"
          onClick={() => void ask()}
          disabled={busy || needsTicker || !question.trim()}
        >
          {busy ? "…" : "Ask"}
        </button>
      </div>
      {suggestions && suggestions.length > 0 && (
        <div className="claude-suggestions" aria-label="Starter questions">
          {suggestions.map((s) => (
            <button key={s} type="button" disabled={busy} onClick={() => {
              setQuestion(s);
              // Caret at the end, so "It's at " is ready for the price.
              requestAnimationFrame(() => {
                const el = inputRef.current;
                if (el) { el.focus(); el.setSelectionRange(s.length, s.length); }
              });
            }}>
              {/* A trailing space means "type the rest": show it as an ellipsis. */}
              {s.endsWith(" ") ? `${s.trimEnd()} …` : s}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

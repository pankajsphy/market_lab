import { useCallback, useEffect, useRef, useState } from "react";
import { askClaude, fetchResearchNotes } from "../api";
import { fmtWhen } from "./ui/primitives";
import { relative } from "../pages/tasks/api";
import type { ResearchNote } from "../types";
import Markdown from "./Markdown";

// A standing structured read on one ticker, in the shape BigBeluga publishes
// an idea: a named level, a bias conditional on it, the scenarios committed to
// before the move rather than after, and an explicit invalidation.
//
// **Separate from the chat on purpose.** Most questions on this page aren't
// asking for a setup read — "what's the news on ZIP" should not come back with
// a Scenario A. So the format lives behind its own button and the conversation
// below stays conversational.
//
// **A fresh session every time, never the chat's.** The system prompt is fixed
// for the life of a CLI subprocess, so reusing the chat's session would answer
// with the research prompt and quietly ignore the format. Sending no
// session_id mints a new one.
//
// The brief is saved as research like any other answer, so the next question
// about the name starts from it.
//
// **It opens on the latest saved brief.** Briefs are also written by a
// scheduled task, and a panel that always opened empty left that morning's
// brief folded away in the research list while inviting a second, identical
// minute of Claude. The saved one is shown with when it was written and the
// price then, so its age is read before its levels are.

/** Older than this, a brief's levels are a previous session's. */
const STALE_HOURS = 20;

function latestBrief(notes: ResearchNote[]): ResearchNote | null {
  return notes
    .filter((n) => n.question === "brief")
    .sort((a, b) => b.asked_at.localeCompare(a.asked_at))[0] ?? null;
}

export default function TickerBrief({
  symbol,
  onSaved,
}: {
  symbol: string | null;
  onSaved?: () => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [saved, setSaved] = useState<ResearchNote | null>(null);

  const loadSaved = useCallback(async () => {
    if (!symbol) { setSaved(null); return; }
    try {
      const data = await fetchResearchNotes(symbol);
      setSaved(latestBrief(data.notes));
    } catch {
      // The saved copy is a convenience; the button still works without it.
    }
  }, [symbol]);

  // A brief is about one ticker, and nothing on it says which. Left on screen
  // after the ticker changes it reads as a brief for the new name — the same
  // levels, the same invalidation, now attached to a different stock. Abort
  // any run in flight too, or its chunks stream into the wrong symbol.
  useEffect(() => {
    abortRef.current?.abort();
    setText("");
    setError(null);
    setElapsed(null);
    setSaved(null);
    void loadSaved();
  }, [symbol, loadSaved]);

  // A scheduled brief can land while this page is open in a background tab.
  useEffect(() => {
    const onFocus = () => { if (!abortRef.current) void loadSaved(); };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [loadSaved]);

  const write = useCallback(async () => {
    if (!symbol || busy) return;
    setText("");
    setError(null);
    setElapsed(null);
    setBusy(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await askClaude(
        {
          // The backend owns the wording; this only has to be non-empty.
          question: "brief",
          mode: "brief",
          session_id: null,
          symbol,
          ktype: null,
          lookback_days: null,
          indicators: null,
        },
        (event) => {
          if (event.type === "text") setText((prev) => prev + event.text);
          else if (event.type === "error") setError(event.error);
          else if (event.type === "done") setElapsed(event.duration_ms);
        },
        controller.signal,
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") setError((err as Error).message);
    } finally {
      setBusy(false);
      abortRef.current = null;
      void loadSaved();
      onSaved?.();
    }
  }, [symbol, busy, onSaved, loadSaved]);

  const stop = () => abortRef.current?.abort();

  return (
    <section className="brief">
      <div className="options-head">
        <span className="panel-title">Brief</span>
        {busy ? (
          <button type="button" onClick={stop}>stop</button>
        ) : (
          <button type="button" onClick={() => void write()} disabled={!symbol}>
            {text || saved ? "Write a new one" : "Write brief"}
          </button>
        )}
      </div>

      {!symbol && <p className="hint">Set a ticker above to write one.</p>}
      {error && <p className="error">{error}</p>}

      {text ? (
        <article className="brief-body">
          <Markdown>{text}</Markdown>
          {busy && <span className="brief-caret" />}
        </article>
      ) : saved && !busy ? (
        <>
          <p className={`hint brief-saved${stale(saved) ? " stale" : ""}`}>
            Saved {fmtWhen(saved.asked_at)} ({relative(saved.asked_at)})
            {saved.price_at_ask !== null && <> · price then {saved.price_at_ask.toFixed(2)}</>}
            {stale(saved) && <> · from an earlier session — its levels may have moved</>}
          </p>
          <article className="brief-body">
            <Markdown>{saved.answer}</Markdown>
          </article>
        </>
      ) : (
        symbol && !busy && !error && (
          <p className="hint">
            A standing read: the level that decides it, the bias while that level holds,
            what each scenario would need, what would invalidate it — and what the whole
            read is worth given the sample sizes behind it.
          </p>
        )
      )}

      {elapsed !== null && !busy && (
        <p className="hint">written in {(elapsed / 1000).toFixed(1)}s · saved to this ticker's research</p>
      )}
    </section>
  );
}

function stale(note: ResearchNote): boolean {
  return Date.now() - new Date(note.asked_at).getTime() > STALE_HOURS * 3_600_000;
}

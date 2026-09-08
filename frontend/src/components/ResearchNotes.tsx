import { useCallback, useEffect, useState } from "react";
import {
  clearResearchNotes,
  deleteResearchNote,
  fetchResearchNotes,
  pinResearchNote,
} from "../api";
import type { ResearchNote } from "../types";

interface Props {
  symbol: string | null;
  /** Bumped by the chat when an answer finishes, so the list picks it up
   *  without the user reloading. */
  refreshKey?: number;
}

// What has already been asked about this ticker, and what gets carried into
// the next question.
//
// Every research answer is cached automatically -- the Claude session is torn
// down after a few idle minutes and a browser reload starts a fresh
// conversation, so without this, work done on Monday is gone by Tuesday.
//
// The two controls exist for opposite reasons. **Delete** is the important
// one: a wrong conclusion that keeps being fed back into the context is worse
// than no cache at all, so there has to be a way to take one out. **Pin**
// keeps a conclusion in the context when a run of quick questions would
// otherwise push it past the recency cut.
//
// Ages and the price at the time are shown on every row because a cached note
// is past reasoning, not a measurement -- a read written 30% ago is about a
// different situation, and that has to be visible without opening it.
function age(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "";
  const days = Math.floor((Date.now() - then) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  return `${days}d ago`;
}

export default function ResearchNotes({ symbol, refreshKey = 0 }: Props) {
  const [notes, setNotes] = useState<ResearchNote[]>([]);
  const [contextLimit, setContextLimit] = useState(6);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!symbol) {
      setNotes([]);
      return;
    }
    setError(null);
    try {
      const data = await fetchResearchNotes(symbol);
      setNotes(data.notes);
      setContextLimit(data.context_limit);
    } catch (err) {
      setError((err as Error).message);
    }
  }, [symbol]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!symbol || notes.length === 0) return null;

  const carried = Math.min(notes.length, contextLimit);

  return (
    <details className="research-notes">
      <summary>
        <span className="panel-title">Cached research</span>
        <span className="panel-count">
          {notes.length} on {symbol} · {carried} carried into the next question
        </span>
      </summary>

      <div className="research-notes-body">
        {error && <p className="error">{error}</p>}

        <ul>
          {notes.map((note) => (
            <li key={note.id} className={note.pinned ? "pinned" : undefined}>
              <div className="research-note-head">
                <button
                  type="button"
                  className="research-note-question"
                  onClick={() => setOpen(open === note.id ? null : note.id)}
                  title={open === note.id ? "Hide the answer" : "Show the answer"}
                >
                  {note.question}
                </button>
                <span className="hint">
                  {age(note.asked_at)}
                  {note.price_at_ask !== null && ` · at ${note.price_at_ask.toFixed(4)}`}
                </span>
                <button
                  type="button"
                  className={note.pinned ? "active" : undefined}
                  disabled={busy}
                  title="Pinned notes are carried into the next question ahead of recent ones"
                  onClick={() => void act(() => pinResearchNote(note.id, !note.pinned))}
                >
                  {note.pinned ? "Pinned" : "Pin"}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  title="Delete — a wrong conclusion that keeps being fed back is worse than no cache"
                  onClick={() => void act(() => deleteResearchNote(note.id))}
                >
                  ✕
                </button>
              </div>
              {open === note.id && <pre className="research-note-answer">{note.answer}</pre>}
            </li>
          ))}
        </ul>

        <button
          type="button"
          disabled={busy}
          onClick={() => void act(() => clearResearchNotes(symbol))}
        >
          Clear all for {symbol}
        </button>
      </div>
    </details>
  );
}

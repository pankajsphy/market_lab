import { useCallback, useEffect, useRef, useState } from "react";
import { askClaude } from "../api";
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

  // A brief is about one ticker, and nothing on it says which. Left on screen
  // after the ticker changes it reads as a brief for the new name — the same
  // levels, the same invalidation, now attached to a different stock. Abort
  // any run in flight too, or its chunks stream into the wrong symbol.
  useEffect(() => {
    abortRef.current?.abort();
    setText("");
    setError(null);
    setElapsed(null);
  }, [symbol]);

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
      onSaved?.();
    }
  }, [symbol, busy, onSaved]);

  const stop = () => abortRef.current?.abort();

  return (
    <section className="brief">
      <div className="options-head">
        <span className="panel-title">Brief</span>
        {busy ? (
          <button type="button" onClick={stop}>stop</button>
        ) : (
          <button type="button" onClick={() => void write()} disabled={!symbol}>
            {text ? "Rewrite brief" : "Write brief"}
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

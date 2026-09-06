import { useCallback, useEffect, useState } from "react";
import type { ChatTurn } from "./types";

/** What survives a page switch or reload for one conversation. */
interface Stored {
  sessionId: string | null;
  turns: ChatTurn[];
}

const PREFIX = "market_lab.claude.";

// Long transcripts are the ones worth keeping, but they're also the ones that
// can push localStorage over its quota. Trimming to the most recent turns
// keeps the useful part -- the backend still holds the *real* conversation,
// so an older turn dropped from display is not lost context for Claude.
const MAX_TURNS = 40;

const EMPTY: Stored = { sessionId: null, turns: [] };

function read(key: string): Stored {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    if (!raw) return EMPTY;
    const parsed = JSON.parse(raw) as Stored;
    return { sessionId: parsed.sessionId ?? null, turns: parsed.turns ?? [] };
  } catch {
    // Private windows, blocked site data, or a stale shape from an older
    // build -- none is a reason to break the panel.
    return EMPTY;
  }
}

/**
 * A Claude conversation that survives navigation, keyed by `scope`.
 *
 * Scope is the chart being discussed (a card id on the dashboard, the ticker
 * on the Analysis page), so each chart keeps its own thread and switching
 * cards doesn't drop you into a conversation about a different symbol.
 *
 * Only the *transcript* lives here. The conversation itself belongs to the
 * backend's Claude Code subprocess; `sessionId` is the handle that reconnects
 * a reloaded page to it. If that subprocess has since been reaped for
 * idleness, the backend starts a fresh one under the same id and the visible
 * history stays -- so the panel reads continuous even when the process behind
 * it was not.
 */
export function useClaudeConversation(scope: string) {
  const [state, setState] = useState<Stored>(() => read(scope));

  // Switching scope swaps in that chart's own thread.
  useEffect(() => {
    setState(read(scope));
  }, [scope]);

  const persist = useCallback(
    (next: Stored) => {
      setState(next);
      try {
        const trimmed: Stored = {
          sessionId: next.sessionId,
          turns: next.turns.slice(-MAX_TURNS),
        };
        localStorage.setItem(PREFIX + scope, JSON.stringify(trimmed));
      } catch {
        // Over quota or storage disabled: the panel keeps working for this
        // session, it just won't outlive it.
      }
    },
    [scope],
  );

  const setTurns = useCallback(
    (update: ChatTurn[] | ((prev: ChatTurn[]) => ChatTurn[])) => {
      setState((prev) => {
        const turns = typeof update === "function" ? update(prev.turns) : update;
        const next = { ...prev, turns };
        try {
          localStorage.setItem(
            PREFIX + scope,
            JSON.stringify({ sessionId: next.sessionId, turns: turns.slice(-MAX_TURNS) }),
          );
        } catch {
          /* see persist */
        }
        return next;
      });
    },
    [scope],
  );

  const setSessionId = useCallback(
    (sessionId: string | null) => setState((prev) => {
      const next = { ...prev, sessionId };
      persist(next);
      return next;
    }),
    [persist],
  );

  const clear = useCallback(() => {
    setState(EMPTY);
    try {
      localStorage.removeItem(PREFIX + scope);
    } catch {
      /* see persist */
    }
  }, [scope]);

  return { turns: state.turns, sessionId: state.sessionId, setTurns, setSessionId, clear };
}

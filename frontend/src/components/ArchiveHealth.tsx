import { useCallback, useEffect, useRef, useState } from "react";
import { fetchArchiveJob, fetchArchiveStatus, startArchiveRefresh } from "../api";
import Term from "./Term";
import type { ArchiveStatus, ArchiveJob } from "../types";

// The state of the chain archive, and the button that feeds it.
//
// **Shown always, not only when something is wrong.** This archive's worst
// failure is silent: nothing breaks, no error appears, and a missing year of
// history is discovered by someone going looking for it. A panel that only
// appears once it is already stale teaches nobody that it exists.
//
// It also sits outside PaperPositions, which renders nothing when there are no
// positions yet — which is exactly when the archive matters most, because it
// has to have been running *before* there is anything to mark.

const POLL_MS = 1500;

export default function ArchiveHealth({ onRefreshed }: { onRefreshed?: () => void }) {
  const [status, setStatus] = useState<ArchiveStatus | null>(null);
  const [job, setJob] = useState<ArchiveJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const load = useCallback(() => {
    fetchArchiveStatus().then(setStatus).catch((e) => setError((e as Error).message));
  }, []);

  useEffect(() => {
    load();
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, [load]);

  // A download of a few dozen paced gateway calls, so it is a background job
  // on the server and a poll here rather than a held-open request.
  const poll = useCallback(() => {
    fetchArchiveJob()
      .then((next) => {
        setJob(next);
        if (next.status === "running") {
          timer.current = window.setTimeout(poll, POLL_MS);
        } else {
          load();
          if (next.status === "done") onRefreshed?.();
        }
      })
      .catch((e) => setError((e as Error).message));
  }, [load, onRefreshed]);

  const refresh = async () => {
    setError(null);
    try {
      setJob(await startArchiveRefresh());
      timer.current = window.setTimeout(poll, POLL_MS);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const running = job?.status === "running";
  const dropped = status?.dropped_symbols ?? [];
  // A day nobody ran could be a market holiday; a symbol that vanished while
  // others recorded could not. Only the second is worth an alarm.
  const missedRuns = (status?.gaps ?? []).filter((g) => !g.definite);

  return (
    <section className="options-section">
      <div className="options-head">
        <span className="panel-title">
          <Term hint="Every option chain this app has recorded. Marks and paper P&L are read from it, never fetched live.">
            Chain archive
          </Term>
        </span>
        <button type="button" onClick={refresh} disabled={running}>
          {running ? "archiving…" : "Archive today"}
        </button>
      </div>

      {error && <p className="error">{error}</p>}

      <p className="hint">
        {status
          ? `${status.rows.toLocaleString()} marks across ${status.symbols} symbols — ${status.detail}.`
          : "reading…"}
      </p>

      {status?.rows === 0 && (
        <p className="hint">
          History starts on the first run and cannot be backfilled — the gateway
          serves only the present, and no vendor here sells the past.
        </p>
      )}

      {dropped.length > 0 && (
        <p className="error">
          {dropped.join(", ")} stopped being archived while other symbols kept
          recording, so this is not a market holiday — those days are missing
          for {dropped.length > 1 ? "those tickers" : "that ticker"} and cannot
          be recovered.
        </p>
      )}

      {status?.stale && (
        <p className="error">
          Last written {status.last_day ?? "never"}
          {status.days_since_last !== null && `, ${status.days_since_last} days ago`}.
          Every paper P&L is marked to that day, not to today.
        </p>
      )}

      {missedRuns.length > 0 && (
        <p className="hint">
          No run on{" "}
          {missedRuns
            .slice(0, 3)
            .map((g) => (g.first === g.last ? g.first : `${g.first}–${g.last}`))
            .join(", ")}
          {missedRuns.length > 3 && ` and ${missedRuns.length - 3} more`} — some
          of these are market holidays, which cannot be told apart from a missed
          run without a trading calendar.
        </p>
      )}

      {job && job.status !== "running" && (
        <p className={job.status === "failed" ? "error" : "hint"}>
          {job.status === "failed"
            ? `Refresh failed: ${job.error}`
            : `Archived ${job.rows ?? 0} rows for ${job.as_of}` +
              (job.exported?.length ? `, exported ${job.exported.length} month(s)` : "") +
              "."}
          {job.notes?.map((note) => ` ${note}.`)}
        </p>
      )}
    </section>
  );
}

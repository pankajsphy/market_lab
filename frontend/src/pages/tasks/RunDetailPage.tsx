import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useToast } from "../../components/ui/controls";
import {
  Badge, Callout, DataTable, DefinitionList, EmptyState, Evidence, MetricTriple, Page, PageHeader, Panel, QuietNote,
  Section, StateBadge, fmtNumber, fmtWhen,
} from "../../components/ui/primitives";
import { useDocumentTitle } from "../../useDocumentTitle";
import { RUN_LABEL, duration, relative, sentence, tasksApi, type Replay, type Run, type RunSummary } from "./api";
import { RunsTable } from "./TaskDetailPage";
import { usePolled } from "./usePolled";

type R = Record<string, unknown>;

/** The part of a run only its kind knows how to show. */
function KindResult({ run }: { run: Run }) {
  const result = (run.result ?? {}) as R;
  const toast = useToast();
  const [replay, setReplay] = useState<Replay | null>(null);

  if (run.kind === "level_watch") {
    const inputs = (run.inputs ?? {}) as R;
    if (!inputs.level) return null;
    return (
      <Panel title="The decision" subtitle={`${inputs.rule === "trade" ? "A trade" : "A close"} ${inputs.direction} the level, on ${inputs.ktype} bars`}>
        <Section>
          <MetricTriple items={[
            { label: "Level", value: fmtNumber(inputs.level as number), caption: `${inputs.direction} breaches` },
            {
              label: inputs.rule === "trade" ? (inputs.direction === "below" ? "Bar low" : "Bar high") : "Bar close",
              value: fmtNumber(result.price as number),
              caption: result.bar_time ? `bar from ${fmtWhen(result.bar_time as string)}` : "no eligible bar",
            },
            {
              label: "Verdict",
              value: result.breached === null || result.breached === undefined ? "—" : result.breached ? "Breached" : "Holding",
              caption: run.mode === "dry_run" ? "dry run — no alert" : undefined,
            },
          ]} />
        </Section>
        <Section>
          <div className="button-row">
            <button className="btn small" onClick={() => tasksApi.replay(run.id).then(setReplay, (e: Error) => toast(e.message, "bad"))}>
              Replay from stored bars
            </button>
            {replay && (
              <Badge tone={replay.matches ? "good" : "bad"}>
                {replay.matches ? "same verdict" : `differs: now ${String(replay.breached)}`}
              </Badge>
            )}
          </div>
          <QuietNote>Re-decides from the bars this run saved, fetching nothing. A different verdict means the decision rule changed since.</QuietNote>
        </Section>
      </Panel>
    );
  }

  if (run.kind === "watchlist_briefs") {
    const written = (result.written ?? []) as { symbol: string; title: string; chars: number; duration_ms: number }[];
    const failed = (result.failed ?? []) as string[];
    return (
      <Panel title="Briefs" subtitle={"Saved as research. Each ticker opens on the Research page with its brief."}>
        {written.length > 0 && (
          <DataTable label="Briefs written">
            <thead><tr><th>Ticker</th><th>Headline</th><th className="num">Took</th></tr></thead>
            <tbody>
              {written.map((w) => (
                <tr key={w.symbol}>
                  <td><Link className="cell-main" to={`/research?symbol=${encodeURIComponent(w.symbol)}`}>{w.symbol}</Link></td>
                  <td>{w.title || "—"}</td>
                  <td className="num">{(w.duration_ms / 1000).toFixed(0)} s</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
        {failed.length > 0 && <Section title="Not written"><ul className="plain-list">{failed.map((f) => <li key={f}>{f}</li>)}</ul></Section>}
      </Panel>
    );
  }

  if (run.kind === "refresh_option_marks") {
    const bySymbol = (result.by_symbol ?? {}) as Record<string, number>;
    const notes = (result.notes ?? []) as string[];
    return (
      <Panel title="Archived" subtitle={result.as_of ? `Session ${result.as_of}` : undefined}>
        {Object.keys(bySymbol).length > 0 && (
          <DataTable label="Contracts per symbol">
            <thead><tr><th>Symbol</th><th className="num">Contracts</th></tr></thead>
            <tbody>
              {Object.entries(bySymbol).map(([s, n]) => (
                <tr key={s}><td className="cell-main">{s}</td><td className="num">{fmtNumber(n, 0)}</td></tr>
              ))}
            </tbody>
          </DataTable>
        )}
        {notes.length > 0 && <Section title="Notes"><ul className="plain-list">{notes.map((n) => <li key={n}>{n}</li>)}</ul></Section>}
      </Panel>
    );
  }

  if (run.kind === "probability_sweep") {
    const failures = (result.failures ?? []) as unknown[];
    return (
      <Panel title="Sweep">
        <Section>
          <MetricTriple items={[
            { label: "Setup rows", value: fmtNumber(result.measured as number, 0) },
            { label: "Tickers", value: fmtNumber(result.tickers as number, 0) },
            { label: "Fetches failed", value: failures.length, caption: result.run_date ? `label ${String(result.run_date)}` : undefined },
          ]} />
        </Section>
      </Panel>
    );
  }
  return null;
}

export default function RunDetailPage() {
  const { runId = "" } = useParams();
  const [live, setLive] = useState(true);
  const { data: run, error } = usePolled<Run>(() => tasksApi.run(runId), 2_500, live);
  useDocumentTitle(run ? `Run · ${run.task_name}` : null);

  const finished = run && run.status !== "queued" && run.status !== "running";
  if (finished && live) setLive(false);

  if (error && !run) return <Page><Callout tone="bad">Could not load this run: {error}</Callout></Page>;
  if (!run) return <Page><QuietNote>Loading run…</QuietNote></Page>;

  const title = run.status === "queued" ? "Waiting for the scheduler"
    : run.status === "running" ? (run.progress ?? "Running…")
      : sentence(run.summary) || RUN_LABEL[run.status];

  return (
    <Page>
      <PageHeader
        back={<Link className="back-link" to={`/tasks/${run.task_id}`}>← {run.task_name}</Link>}
        eyebrow={`${run.mode === "dry_run" ? "Dry run" : "Scheduled run"} · v${run.task_version}`}
        title={title}
        subtitle={<><StateBadge state={run.status} label={RUN_LABEL[run.status]} /> As of {fmtWhen(run.scheduled_for)} · {relative(run.scheduled_for)}</>}
      />

      {run.status === "queued" && (
        <QuietNote>One run happens at a time; this one starts when the run ahead of it finishes. The page updates on its own.</QuietNote>
      )}
      {run.error && <Callout tone="bad">{run.error}</Callout>}
      {run.status === "insufficient_data" && (
        <Callout tone="warn">The run could not decide. That is never read as success: it does not unlock enabling, and it never closes an alert.</Callout>
      )}

      <div className="grid-2">
        <div className="stack">
          {finished ? <KindResult run={run} /> : null}
          {finished && (
            <Panel title="Evidence">
              <Section>
                <Evidence summary="Inputs the decision used" data={run.inputs ?? {}} />
                <Evidence summary="Full result" data={run.result ?? {}} />
              </Section>
            </Panel>
          )}
        </div>
        <Panel title="Timing">
          <Section>
            <DefinitionList items={[
              ["As of", fmtWhen(run.scheduled_for)],
              ["Queued", fmtWhen(run.created_at)],
              ["Started", fmtWhen(run.started_at)],
              ["Finished", fmtWhen(run.completed_at)],
              ["Took", duration(run.started_at, run.completed_at)],
            ]} />
            <QuietNote>“As of” is the slot the run answers for. A run that started late after the backend was down still answers for its own slot.</QuietNote>
          </Section>
        </Panel>
      </div>
    </Page>
  );
}

export function RunsPage() {
  useDocumentTitle("Run history");
  const { data: runs, error } = usePolled<RunSummary[]>(() => tasksApi.runs(undefined, 200), 15_000);
  return (
    <Page>
      <PageHeader
        eyebrow="Operations"
        title="Run history"
        subtitle="Every run of every task, newest first, including dry runs."
        actions={<Link className="btn" to="/tasks">Tasks</Link>}
      />
      {error && <Callout tone="bad">Could not load runs: {error}</Callout>}
      <Panel>
        {!runs ? <div className="section quiet-note">Loading runs…</div>
          : runs.length === 0 ? <EmptyState symbol="◴" title="No runs yet">A task’s first run is its dry run.</EmptyState>
            : <RunsTable runs={runs} showTask />}
      </Panel>
    </Page>
  );
}

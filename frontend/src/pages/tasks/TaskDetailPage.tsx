import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Dialog, DialogClose, useToast } from "../../components/ui/controls";
import {
  Callout, Cell2, DataTable, DefinitionList, Evidence, Page, PageHeader, Panel, PullQuote, QuietNote, Section,
  StateBadge, fmtWhen,
} from "../../components/ui/primitives";
import { useDocumentTitle } from "../../useDocumentTitle";
import { RUN_LABEL, duration, relative, sentence, tasksApi, type RunSummary, type TaskDetail } from "./api";
import { usePolled } from "./usePolled";
import { versionLine } from "./TasksPage";

function paramText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "default";
  if (Array.isArray(value)) return value.join(", ");
  return String(value);
}

function Step({ done, title, children }: { done: boolean; title: string; children: React.ReactNode }) {
  return (
    <li className={`gate${done ? " done" : ""}`}>
      <span className="gate-mark" aria-hidden="true">{done ? "✓" : "○"}</span>
      <div>
        <div className="gate-title">{title}<span className="sr-only">{done ? " (done)" : " (to do)"}</span></div>
        {children}
      </div>
    </li>
  );
}

export function RunsTable({ runs, showTask }: { runs: RunSummary[]; showTask?: boolean }) {
  return (
    <DataTable label="Runs">
      <thead>
        <tr>
          <th>Result</th>{showTask && <th>Task</th>}<th>As of</th><th>Kind of run</th><th className="num">Took</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.id}>
            <td>
              <Cell2
                main={<Link className="cell-main" to={`/runs/${r.id}`}>{sentence(r.summary) || RUN_LABEL[r.status]}</Link>}
                sub={<StateBadge state={r.status} label={RUN_LABEL[r.status]} />}
              />
            </td>
            {showTask && (
              <td><Cell2 main={<Link className="cell-main" to={`/tasks/${r.task_id}`}>{r.task_name}</Link>} sub={`v${r.task_version}`} /></td>
            )}
            <td>{fmtWhen(r.scheduled_for)}<span className="cell-sub">{relative(r.scheduled_for)}</span></td>
            <td>{r.mode === "dry_run" ? "Dry run" : "Scheduled"}{!showTask && <span className="cell-sub">v{r.task_version}</span>}</td>
            <td className="num">{duration(r.started_at, r.completed_at)}</td>
          </tr>
        ))}
      </tbody>
    </DataTable>
  );
}

export default function TaskDetailPage() {
  const { taskId = "" } = useParams();
  const toast = useToast();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [busyRun, setBusyRun] = useState(false);
  // Poll fast only while this task has a run in flight.
  const { data: task, error, reload } = usePolled<TaskDetail>(() => tasksApi.get(taskId), busyRun ? 3_000 : 30_000);
  const { data: kinds } = usePolled(() => tasksApi.kinds(), 3_600_000);
  useDocumentTitle(task?.name ?? null);

  const inFlight = task?.recent_runs.find((r) => r.status === "queued" || r.status === "running");
  if (Boolean(inFlight) !== busyRun) setBusyRun(Boolean(inFlight));
  const lastDry = task?.recent_runs.find((r) => r.mode === "dry_run" && r.task_version === task.current_version);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      toast(label);
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
      reload();
    } finally {
      setBusy(false);
    }
  };

  if (error && !task) {
    return <Page><Callout tone="bad">Could not load this task: {error}</Callout><Link to="/tasks">Back to tasks</Link></Page>;
  }
  if (!task) return <Page><QuietNote>Loading task…</QuietNote></Page>;

  const pending = task.enabled && !task.gates.active_is_current;
  const ready = task.gates.reviewed && task.gates.dry_run;

  return (
    <Page>
      <PageHeader
        back={<Link className="back-link" to="/tasks">← Tasks</Link>}
        eyebrow={task.kind_label}
        title={task.name}
        subtitle={`${task.schedule_text} · ${versionLine(task)}`}
        actions={
          <>
            <Link className="btn" to={`/tasks/${task.id}/edit`}>Edit</Link>
            {task.enabled ? (
              <button className="btn" disabled={busy} onClick={() => void act("Paused", () => tasksApi.pause(task.id))}>Pause</button>
            ) : (
              <button className="btn primary" disabled={busy || !ready}
                      title={ready ? undefined : "Review and dry-run this version first"}
                      onClick={() => void act("Enabled", () => tasksApi.enable(task.id))}>Enable</button>
            )}
            <Dialog
              title={`Delete “${task.name}”?`}
              description="Its versions, run history and alerts are deleted with it. This cannot be undone."
              trigger={<button className="btn">Delete</button>}
            >
              <div className="button-row dialog-actions">
                <DialogClose asChild><button className="btn">Keep it</button></DialogClose>
                <button className="btn danger" onClick={() => void tasksApi.remove(task.id).then(
                  () => { toast(`Deleted ${task.name}`); navigate("/tasks"); },
                  (e: Error) => toast(e.message, "bad"),
                )}>Delete task</button>
              </div>
            </Dialog>
          </>
        }
      />

      {task.open_alerts > 0 && (
        <Callout tone="bad">
          An alert is open: the latest decision was a breach.{" "}
          {task.last_run_id && <Link to={`/runs/${task.last_run_id}`}>See the run</Link>}
        </Callout>
      )}
      {pending && (
        <Callout tone="info">
          Version {task.active_version} is still the one running. Version {task.current_version} replaces it once it
          has been reviewed, dry-run and enabled.
        </Callout>
      )}

      <PullQuote label="What it does">{task.what}{task.description && <><br /><span className="muted">{task.description}</span></>}</PullQuote>

      <div className="grid-2">
        <Panel title="Recent runs" subtitle="Newest first. A run answers for the time it was scheduled, even when it ran late.">
          {task.recent_runs.length ? <RunsTable runs={task.recent_runs} /> : (
            <div className="section quiet-note">No runs yet. A dry run is the first.</div>
          )}
        </Panel>

        <div className="stack">
          <Panel title={`Before v${task.current_version} runs unattended`}>
            <ol className="gates">
              <Step done={task.gates.reviewed} title="Review this version">
                {task.gates.reviewed ? (
                  <QuietNote>Reviewed. Any edit makes a new version that needs reviewing again.</QuietNote>
                ) : (
                  <>
                    <QuietNote>Check the definition below. Approving it approves exactly these settings and this schedule.</QuietNote>
                    <button className="btn small soft" disabled={busy}
                            onClick={() => void act("Marked reviewed", () => tasksApi.review(task.id, task.checksum))}>
                      I’ve reviewed v{task.current_version}
                    </button>
                  </>
                )}
              </Step>
              <Step done={task.gates.dry_run} title="Complete a dry run">
                {lastDry && (lastDry.status === "queued" || lastDry.status === "running") ? (
                  <QuietNote>
                    <StateBadge state={lastDry.status} /> <Link to={`/runs/${lastDry.id}`}>Watch it</Link>
                  </QuietNote>
                ) : (
                  <>
                    {lastDry && !task.gates.dry_run && (
                      <QuietNote>
                        The last dry run ended <StateBadge state={lastDry.status} label={RUN_LABEL[lastDry.status]} /> —
                        only one that decides something counts. <Link to={`/runs/${lastDry.id}`}>See why</Link>
                      </QuietNote>
                    )}
                    <QuietNote>{task.gates.dry_run ? "Done. " : ""}{kinds?.find((k) => k.name === task.kind)?.dry_run_note}</QuietNote>
                    <button className="btn small soft" disabled={busy || Boolean(inFlight)}
                            onClick={() => void act("Dry run queued", async () => {
                              const r = await tasksApi.dryRun(task.id);
                              if (!r.scheduler_running) toast("The scheduler is not running in this backend, so the run will wait.", "bad");
                            })}>
                      {task.gates.dry_run ? "Dry-run again" : "Start dry run"}
                    </button>
                  </>
                )}
              </Step>
              <Step done={task.enabled && task.gates.active_is_current} title="Enable it">
                {task.enabled && task.gates.active_is_current ? (
                  <QuietNote>Running. Next {relative(task.next_run_at)} — {fmtWhen(task.next_run_at)}.</QuietNote>
                ) : (
                  <button className="btn small primary" disabled={busy || !ready}
                          onClick={() => void act("Enabled", () => tasksApi.enable(task.id))}>
                    {pending ? `Switch to v${task.current_version}` : "Enable"}
                  </button>
                )}
              </Step>
            </ol>
          </Panel>

          <Panel title="Definition" subtitle={`v${task.current_version} · checksum ${task.checksum.slice(0, 10)}`}>
            <Section>
              <DefinitionList items={[
                ["Kind", task.kind_label],
                ["Schedule", task.schedule_text],
                ["Next run", task.enabled ? `${fmtWhen(task.next_run_at)} (${relative(task.next_run_at)})` : "not scheduled"],
                ...Object.entries(task.params).map(([k, v]) => [sentence(k.replace(/_/g, " ")), paramText(v)] as [string, string]),
              ]} />
            </Section>
            <Section>
              <Evidence summary="Stored definition" data={{ params: task.params, schedule: task.schedule }} />
              <Evidence summary={`Audit log (${task.audit.length})`} data={task.audit.map((a) => `${a.at}  ${a.action}  ${a.detail}`).join("\n")} />
            </Section>
          </Panel>
        </div>
      </div>
    </Page>
  );
}


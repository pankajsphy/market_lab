import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Toggle, useToast } from "../../components/ui/controls";
import {
  Badge, Callout, Cell2, DataTable, EmptyState, Page, PageHeader, Panel, Stat, StatRow, StateBadge, fmtWhen,
} from "../../components/ui/primitives";
import { useDocumentTitle } from "../../useDocumentTitle";
import { relative, sentence, stateLabel, tasksApi, type Alert, type Task } from "./api";
import { usePolled } from "./usePolled";

/** "v3 · reviewed · v2 active" -- the version story in one muted line. */
export function versionLine(t: Task): string {
  const parts = [`v${t.current_version}`];
  if (t.active_version !== null && t.active_version !== t.current_version) {
    parts.push(t.gates.reviewed ? "reviewed" : "draft", `v${t.active_version} active`);
  } else if (!t.enabled) {
    parts.push(t.gates.reviewed && t.gates.dry_run ? "ready to enable" : t.gates.reviewed ? "needs a dry run" : "needs review");
  }
  return parts.join(" · ");
}

export default function TasksPage() {
  useDocumentTitle("Tasks");
  const toast = useToast();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const { data, error, reload } = usePolled(() => tasksApi.list(), 15_000);
  const { data: alerts } = usePolled<Alert[]>(() => tasksApi.alerts("open"), 15_000);

  const tasks = useMemo(() => {
    const q = query.trim().toLowerCase();
    const all = data?.tasks ?? [];
    return q ? all.filter((t) => `${t.name} ${t.what} ${t.kind_label}`.toLowerCase().includes(q)) : all;
  }, [data, query]);

  const toggle = async (t: Task, on: boolean) => {
    try {
      await (on ? tasksApi.enable(t.id) : tasksApi.pause(t.id));
      toast(on ? `${t.name} enabled` : `${t.name} paused`);
      reload();
    } catch (e) {
      toast((e as Error).message, "bad");
    }
  };

  const stats = data?.stats;
  return (
    <Page>
      <PageHeader
        eyebrow="Operations"
        title="Tasks"
        subtitle="Jobs the backend runs on a schedule. Each one is reviewed and dry-run before it runs unattended."
        actions={
          <>
            <Link className="btn" to="/runs">Run history</Link>
            <Link className="btn primary" to="/tasks/new">New task</Link>
          </>
        }
      />

      {error && <Callout tone="bad">Could not load tasks: {error}</Callout>}

      <StatRow>
        <Stat label="Enabled" value={stats ? `${stats.enabled} of ${stats.total}` : "…"} />
        <Stat label="Open alerts" value={stats?.open_alerts ?? "…"} tone={stats?.open_alerts ? "bad" : undefined}
              caption={stats?.open_alerts ? "see below" : "nothing breached"} />
        <Stat label="Failed last run" value={stats?.failed_last_run ?? "…"}
              tone={stats?.failed_last_run ? "warn" : undefined} />
        <Stat label="Next run" value={stats ? relative(stats.next_run_at) : "…"}
              caption={stats?.next_run_at ? fmtWhen(stats.next_run_at) : "nothing scheduled"} />
      </StatRow>

      {alerts && alerts.length > 0 && (
        <Panel title="Open alerts" subtitle="Each stays open until two clean runs in a row; a run that could not decide never closes one.">
          <DataTable label="Open alerts">
            <thead><tr><th>Task</th><th>Since</th><th>Recovery</th><th /></tr></thead>
            <tbody>
              {alerts.map((a) => (
                <tr key={a.id}>
                  <td>
                    <Cell2 main={<Link className="cell-main" to={`/tasks/${a.task_id}`}>{a.task_name}</Link>}
                           sub={sentence(String(a.detail?.summary ?? ""))} />
                  </td>
                  <td>{fmtWhen(a.opened_at)}<span className="cell-sub">{relative(a.opened_at)}</span></td>
                  <td>{a.healthy_count ? <Badge tone="warn">{a.healthy_count} of 2 clean</Badge> : <Badge tone="bad">breached</Badge>}</td>
                  <td className="num"><Link className="btn small" to={`/runs/${a.last_run_id}`}>Latest run</Link></td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </Panel>
      )}

      <Panel
        title="All tasks"
        actions={
          <input className="input" type="search" placeholder="Search tasks" aria-label="Search tasks"
                 value={query} onChange={(e) => setQuery(e.target.value)} />
        }
      >
        {!data ? (
          <div className="section quiet-note">Loading tasks…</div>
        ) : data.tasks.length === 0 ? (
          <EmptyState symbol="◴" title="No tasks yet">
            <p>Archive option chains each morning, rerun the sweep weekly, or watch a level.</p>
            <Link className="btn primary" to="/tasks/new">Create the first task</Link>
          </EmptyState>
        ) : tasks.length === 0 ? (
          <div className="section quiet-note">No task matches “{query}”.</div>
        ) : (
          <DataTable label="Tasks">
            <thead>
              <tr><th>Task</th><th className="hide-narrow">What it does</th><th>Schedule</th><th>Last result</th><th>Enabled</th></tr>
            </thead>
            <tbody>
              {tasks.map((t) => (
                <tr key={t.id} className="row-link" onClick={(e) => {
                  if ((e.target as HTMLElement).closest("a, button")) return;
                  navigate(`/tasks/${t.id}`);
                }}>
                  <td><Cell2 main={<Link className="cell-main" to={`/tasks/${t.id}`}>{t.name}</Link>} sub={versionLine(t)} /></td>
                  <td className="hide-narrow"><Cell2 main={<span className="cell-plain">{t.what}</span>} sub={t.kind_label} /></td>
                  <td>
                    <Cell2 main={<span className="cell-plain">{t.schedule_text}</span>}
                           sub={t.enabled ? `next ${relative(t.next_run_at)}` : "not scheduled"} />
                  </td>
                  <td>
                    {t.open_alerts ? <Badge tone="bad">alert open</Badge> : <StateBadge state={t.last_state} label={stateLabel(t.last_state)} />}
                    {t.last_run_id && (
                      <Link className="cell-sub" to={`/runs/${t.last_run_id}`}>view run</Link>
                    )}
                  </td>
                  <td>
                    <Toggle label={`${t.enabled ? "Pause" : "Enable"} ${t.name}`} checked={t.enabled}
                            onChange={(on) => void toggle(t, on)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </Panel>
    </Page>
  );
}

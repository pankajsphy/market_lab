// Types and calls for /api/tasks and /api/runs. The backend owns every rule;
// these only carry its answers, and a refusal arrives as an Error whose
// message is the server's own sentence.

export type JsonSchema = {
  type?: string;
  title?: string;
  description?: string;
  enum?: string[];
  items?: JsonSchema;
  anyOf?: JsonSchema[];
  default?: unknown;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  maxLength?: number;
  properties?: Record<string, JsonSchema>;
  required?: string[];
};

export type Window = { tz: string; start: string; end: string; weekdays: number[] };
export type Schedule =
  | { type: "interval"; minutes: number; window?: Window | null }
  | { type: "weekly_at"; time: string; tz: string; weekdays: number[] };

export type TaskKind = {
  name: string;
  label: string;
  summary: string;
  params_schema: JsonSchema;
  default_params: Record<string, unknown>;
  default_schedule: Schedule;
  default_schedule_text: string;
  dry_run_note: string;
  raises_alerts: boolean;
};

export type RunStatus = "queued" | "running" | "succeeded" | "failed" | "insufficient_data" | "cancelled";

export type RunSummary = {
  id: string;
  task_id: string;
  task_version: number;
  task_name: string;
  kind: string;
  mode: "scheduled" | "dry_run";
  scheduled_for: string;
  status: RunStatus;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  summary: string | null;
  error: string | null;
};

export type Run = RunSummary & {
  inputs: Record<string, unknown> | null;
  result: Record<string, unknown> | null;
  progress?: string | null;
};

export type Task = {
  id: string;
  name: string;
  kind: string;
  kind_label: string;
  description: string;
  enabled: boolean;
  current_version: number;
  active_version: number | null;
  next_run_at: string | null;
  last_state: string;
  last_run_id: string | null;
  created_at: string;
  updated_at: string;
  params: Record<string, unknown>;
  schedule: Schedule;
  checksum: string;
  reviewed: boolean;
  validated_run_id: string | null;
  open_alerts: number;
  what: string;
  schedule_text: string;
  raises_alerts: boolean;
  gates: { reviewed: boolean; dry_run: boolean; active_is_current: boolean };
};

export type TaskDetail = Task & {
  recent_runs: RunSummary[];
  versions: { version: number; checksum: string; reviewed: number; validated_run_id: string | null; created_at: string }[];
  audit: { at: string; action: string; detail: string }[];
};

export type TaskList = {
  tasks: Task[];
  stats: { total: number; enabled: number; open_alerts: number; failed_last_run: number; next_run_at: string | null };
};

export type Preview = {
  what: string;
  schedule_text: string;
  next_runs: string[];
  params: Record<string, unknown>;
  schedule: Schedule;
};

export type Alert = {
  id: string;
  task_id: string;
  task_name: string;
  state: "open" | "resolved" | "superseded";
  healthy_count: number;
  opened_run_id: string;
  last_run_id: string;
  opened_at: string;
  resolved_at: string | null;
  detail: Record<string, unknown> | null;
};

export type SchedulerHealth = {
  leader: boolean;
  healthy: boolean;
  started_at: string | null;
  last_tick: string | null;
  last_error: string | null;
  current_run: string | null;
  progress: string | null;
  queued: number;
  open_alerts: number;
  next_run_at: string | null;
};

export type Replay = {
  breached: boolean | null;
  bar_time: string | null;
  price: number | null;
  reason: string;
  stored_breached: boolean | null;
  matches: boolean;
};

async function call<T>(path: string, init?: { method?: string; body?: unknown }): Promise<T> {
  const res = await fetch(path, {
    method: init?.method ?? "GET",
    headers: init?.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.body !== undefined ? JSON.stringify(init.body) : undefined,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    // FastAPI's 422 for a malformed body is a list; the service's own
    // refusals are a sentence.
    const detail = Array.isArray(body.detail)
      ? body.detail.map((d: { msg: string }) => d.msg).join("; ")
      : body.detail;
    throw new Error(detail ?? `${init?.method ?? "GET"} ${path} failed: ${res.status}`);
  }
  return res.json();
}

export const tasksApi = {
  kinds: () => call<TaskKind[]>("/api/tasks/kinds"),
  health: () => call<SchedulerHealth>("/api/tasks/health"),
  list: () => call<TaskList>("/api/tasks"),
  get: (id: string) => call<TaskDetail>(`/api/tasks/${id}`),
  alerts: (state: "open" | "resolved" | "" = "open") => call<Alert[]>(`/api/tasks/alerts?state=${state}`),
  preview: (kind: string, params: Record<string, unknown>, schedule: Schedule) =>
    call<Preview>("/api/tasks/preview", { method: "POST", body: { kind, params, schedule } }),
  create: (body: { name: string; kind: string; params: Record<string, unknown>; schedule: Schedule; description: string }) =>
    call<Task>("/api/tasks", { method: "POST", body }),
  save: (id: string, body: { expectedVersion: number; params: Record<string, unknown>; schedule: Schedule; name: string; description: string }) =>
    call<Task>(`/api/tasks/${id}`, { method: "PUT", body }),
  review: (id: string, checksum: string) => call<Task>(`/api/tasks/${id}/review`, { method: "POST", body: { checksum } }),
  dryRun: (id: string) => call<{ run_id: string; scheduler_running: boolean }>(`/api/tasks/${id}/dry-run`, { method: "POST" }),
  enable: (id: string) => call<Task>(`/api/tasks/${id}/enable`, { method: "POST" }),
  pause: (id: string) => call<Task>(`/api/tasks/${id}/pause`, { method: "POST" }),
  remove: (id: string) => call<{ deleted: string }>(`/api/tasks/${id}`, { method: "DELETE" }),
  runs: (taskId?: string, limit = 100) =>
    call<RunSummary[]>(`/api/runs?limit=${limit}${taskId ? `&task_id=${taskId}` : ""}`),
  run: (id: string) => call<Run>(`/api/runs/${id}`),
  replay: (id: string) => call<Replay>(`/api/runs/${id}/replay`, { method: "POST" }),
};

// ------------------------------------------------------------------ words

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export const RUN_LABEL: Record<RunStatus, string> = {
  queued: "queued",
  running: "running",
  succeeded: "succeeded",
  failed: "failed",
  insufficient_data: "could not decide",
  cancelled: "cancelled",
};

/** Run summaries are written lowercase for log lines; as a heading they start with a capital. */
export function sentence(text: string | null | undefined): string {
  return text ? text[0].toUpperCase() + text.slice(1) : "";
}

const STATE_LABEL: Record<string, string> = {
  waiting: "first run pending",
  draft: "draft",
  breach: "breached",
  insufficient_data: "could not decide",
};
export function stateLabel(state: string): string {
  return STATE_LABEL[state] ?? state.replace(/_/g, " ");
}

/** "in 3 h", "12 min ago" -- for next-run and last-run columns. */
export function relative(value: string | null | undefined): string {
  if (!value) return "—";
  const diff = new Date(value).getTime() - Date.now();
  const abs = Math.abs(diff);
  const unit =
    abs < 60_000 ? "less than a minute"
      : abs < 3_600_000 ? `${Math.round(abs / 60_000)} min`
        : abs < 172_800_000 ? `${Math.round(abs / 3_600_000)} h`
          : `${Math.round(abs / 86_400_000)} days`;
  return diff >= 0 ? `in ${unit}` : `${unit} ago`;
}

export function duration(start: string | null, end: string | null): string {
  if (!start || !end) return "—";
  const s = (new Date(end).getTime() - new Date(start).getTime()) / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

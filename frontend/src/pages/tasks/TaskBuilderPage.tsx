import { useEffect, useId, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useToast } from "../../components/ui/controls";
import { Callout, Page, PageHeader, Panel, PullQuote, QuietNote, Section, fmtWhen } from "../../components/ui/primitives";
import { useDebounced } from "../../useDebounced";
import { useDocumentTitle } from "../../useDocumentTitle";
import { relative, tasksApi, type Preview, type Schedule, type TaskDetail, type TaskKind } from "./api";
import { ParamsForm, ScheduleEditor } from "./forms";

// One page for creating and editing. Three numbered steps because the order
// is real -- the kind decides which settings exist, and the settings decide
// what a sensible schedule is -- and a right-hand panel that restates, in the
// server's own words, what will run and when, before anything is saved.

type Params = Record<string, unknown>;

export default function TaskBuilderPage() {
  const { taskId } = useParams();
  const editing = Boolean(taskId);
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const toast = useToast();
  const nameId = useId();
  const descId = useId();

  const [kinds, setKinds] = useState<TaskKind[] | null>(null);
  const [existing, setExisting] = useState<TaskDetail | null>(null);
  const [kindName, setKindName] = useState<string>(search.get("kind") ?? "");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [params, setParams] = useState<Params>({});
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  useDocumentTitle(editing ? (existing ? `Edit ${existing.name}` : null) : "New task");

  useEffect(() => {
    tasksApi.kinds().then(setKinds, (e: Error) => setLoadError(e.message));
    if (taskId) {
      tasksApi.get(taskId).then((t) => {
        setExisting(t);
        setKindName(t.kind);
        setName(t.name);
        setDescription(t.description);
        setParams(t.params);
        setSchedule(t.schedule);
      }, (e: Error) => setLoadError(e.message));
    }
  }, [taskId]);

  const kind = kinds?.find((k) => k.name === kindName) ?? null;

  const chooseKind = (k: TaskKind) => {
    if (editing) return;
    setKindName(k.name);
    setParams({ ...k.default_params });
    setSchedule(k.default_schedule);
    if (!name || kinds?.some((x) => x.label === name)) setName(k.label);
  };

  // A ?kind= link starts with that kind's defaults.
  useEffect(() => {
    if (!editing && kinds && kindName && schedule === null) {
      const k = kinds.find((x) => x.name === kindName);
      if (k) chooseKind(k);
    }
  }, [kinds]);

  const draft = useDebounced(JSON.stringify({ kindName, params, schedule }), 350);
  useEffect(() => {
    if (!kindName || !schedule) return;
    let cancelled = false;
    tasksApi.preview(kindName, params, schedule).then(
      (p) => { if (!cancelled) { setPreview(p); setPreviewError(null); } },
      (e: Error) => { if (!cancelled) { setPreview(null); setPreviewError(e.message); } },
    );
    return () => { cancelled = true; };
  }, [draft]);

  const save = async () => {
    if (!kind || !schedule) return;
    setSaving(true);
    setSaveError(null);
    try {
      const saved = existing
        ? await tasksApi.save(existing.id, { expectedVersion: existing.current_version, params, schedule, name, description })
        : await tasksApi.create({ name, kind: kind.name, params, schedule, description });
      toast(existing ? `Saved v${saved.current_version}` : "Task created");
      navigate(`/tasks/${saved.id}`);
    } catch (e) {
      setSaveError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  if (loadError) return <Page><Callout tone="bad">{loadError}</Callout></Page>;
  if (!kinds || (editing && !existing)) return <Page><QuietNote>Loading…</QuietNote></Page>;

  const canSave = Boolean(kind && schedule && name.trim() && preview && !previewError && !saving);

  return (
    <Page>
      <PageHeader
        back={<Link className="back-link" to={existing ? `/tasks/${existing.id}` : "/tasks"}>← {existing ? existing.name : "Tasks"}</Link>}
        eyebrow={editing ? `Edit · creates v${(existing?.current_version ?? 0) + 1}` : "New task"}
        title={editing ? existing!.name : "Set up a task"}
        subtitle={editing
          ? "Saving makes a new version. The running one keeps running until the new one is reviewed, dry-run and enabled."
          : "Nothing runs until you have reviewed it and seen a dry run work."}
      />

      <div className="grid-2">
        <div className="stack">
          <Panel title={<><span className="step-no">1</span>What should run</>}>
            <Section>
              {editing ? (
                <QuietNote>{kind?.label}. The kind of a task cannot change; create a new task instead.</QuietNote>
              ) : (
                <div className="kind-grid" role="radiogroup" aria-label="Kind of task">
                  {kinds.map((k) => (
                    <button key={k.name} type="button" role="radio" aria-checked={k.name === kindName}
                            className={`kind-card${k.name === kindName ? " on" : ""}`} onClick={() => chooseKind(k)}>
                      <span className="kind-label">{k.label}</span>
                      <span className="kind-summary">{k.summary}</span>
                    </button>
                  ))}
                </div>
              )}
            </Section>
            {kind && (
              <Section>
                <div className="form-grid">
                  <div className="form-field">
                    <label htmlFor={nameId}>Name</label>
                    <input id={nameId} value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
                  </div>
                  <div className="form-field">
                    <label htmlFor={descId}>Notes <span className="muted">(optional)</span></label>
                    <textarea id={descId} rows={2} value={description} maxLength={1000}
                              onChange={(e) => setDescription(e.target.value)} />
                  </div>
                </div>
              </Section>
            )}
          </Panel>

          {kind && (
            <Panel title={<><span className="step-no">2</span>Settings</>}>
              <Section><ParamsForm kind={kind} params={params} onChange={setParams} /></Section>
            </Panel>
          )}

          {kind && schedule && (
            <Panel title={<><span className="step-no">3</span>When</>}
                   subtitle={`Suggested for this kind: ${kind.default_schedule_text}`}>
              <Section><ScheduleEditor value={schedule} onChange={setSchedule} /></Section>
            </Panel>
          )}
        </div>

        <div className="stack sticky">
          <Panel title="What will run">
            {!kind ? (
              <Section><QuietNote>Choose what the task does.</QuietNote></Section>
            ) : previewError ? (
              <Section><Callout tone="warn">{previewError}</Callout></Section>
            ) : !preview ? (
              <Section><QuietNote>Checking…</QuietNote></Section>
            ) : (
              <>
                <Section>
                  <PullQuote>{preview.what}, {preview.schedule_text}.</PullQuote>
                </Section>
                <Section title="Next three runs, once enabled">
                  <ul className="plain-list">
                    {preview.next_runs.map((r) => (
                      <li key={r}>{fmtWhen(r)} <span className="muted">· {relative(r)}</span></li>
                    ))}
                  </ul>
                  <QuietNote>Shown in your browser’s time zone.</QuietNote>
                </Section>
                <Section title="The dry run">
                  <QuietNote>{kind.dry_run_note}</QuietNote>
                  {kind.raises_alerts && (
                    <QuietNote>Scheduled runs open an alert on a breach, and close it after two clean runs in a row.</QuietNote>
                  )}
                </Section>
              </>
            )}
            <Section>
              {saveError && <Callout tone="bad">{saveError}</Callout>}
              <div className="button-row">
                <button className="btn primary" disabled={!canSave} onClick={() => void save()}>
                  {saving ? "Saving…" : editing ? `Save as v${(existing?.current_version ?? 0) + 1}` : "Create task"}
                </button>
                <Link className="btn" to={existing ? `/tasks/${existing.id}` : "/tasks"}>Cancel</Link>
              </div>
              <QuietNote>Next: review it, then start a dry run, from the task’s page.</QuietNote>
            </Section>
          </Panel>
        </div>
      </div>
    </Page>
  );
}

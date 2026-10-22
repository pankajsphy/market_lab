import { useEffect, useId, useState } from "react";
import { QuietNote } from "../../components/ui/primitives";
import { Select, Toggle } from "../../components/ui/controls";
import { WEEKDAYS, type JsonSchema, type Schedule, type TaskKind } from "./api";

// The builder's two halves. Settings are generated from each kind's pydantic
// schema, so a new kind or a new field needs no frontend change; the server
// still validates everything, and its sentence is what the user sees.

type Params = Record<string, unknown>;

/** `T | None` arrives as anyOf [T, null]; unwrap it and remember it was optional. */
function resolve(schema: JsonSchema): { s: JsonSchema; nullable: boolean } {
  if (schema.anyOf) {
    const inner = schema.anyOf.find((x) => x.type !== "null") ?? {};
    return { s: { ...inner, title: schema.title, description: schema.description }, nullable: true };
  }
  return { s: schema, nullable: false };
}

// Fields that only matter given another field's value. Kept here, by kind,
// rather than invented in the schema: there are two, and both are obvious.
const SHOWN_WHEN: Record<string, Record<string, (p: Params) => boolean>> = {
  watchlist_briefs: { tickers: (p) => p.source === "tickers" },
  refresh_price_forecasts: { tickers: (p) => p.source === "tickers" },
  evaluate_price_forecasts: { tickers: (p) => p.source === "tickers" },
};

// Words for enum values the schema can only spell as identifiers.
const ENUM_LABEL: Record<string, string> = {
  held: "Held positions",
  forecast_watchlist: "Forecast watchlist",
  ensemble: "Ensemble",
  markov: "Volatility Markov",
  dtmc: "DTMC",
  dtmc2: "Second-order DTMC",
  hmm: "HMM",
  watchlist: "The watchlist",
  tickers: "Tickers I list",
  trade: "A trade through it (wave-entry invalidation)",
  close: "A close beyond it (structural level)",
  above: "Above the level",
  below: "Below the level",
  swing: "Swing",
  intraday: "Intraday",
};

/** Comma-separated tickers, held as text so typing a comma is not undone. */
function ListInput({ id, value, onChange, placeholder }: {
  id: string; value: string[] | null | undefined; onChange: (v: string[] | null) => void; placeholder?: string;
}) {
  const [text, setText] = useState((value ?? []).join(", "));
  useEffect(() => {
    // Accept an outside change (switching kinds) without fighting the typist.
    const parsed = text.split(",").map((t) => t.trim()).filter(Boolean);
    if ((value ?? []).join(",") !== parsed.join(",")) setText((value ?? []).join(", "));
  }, [value]);
  return (
    <input
      id={id}
      value={text}
      placeholder={placeholder}
      onChange={(e) => {
        setText(e.target.value);
        const items = e.target.value.split(",").map((t) => t.trim()).filter(Boolean);
        onChange(items.length ? items : null);
      }}
    />
  );
}

function NumberInput({ id, value, onChange, nullable, s }: {
  id: string; value: unknown; onChange: (v: number | null) => void; nullable: boolean; s: JsonSchema;
}) {
  const [text, setText] = useState(value === null || value === undefined ? "" : String(value));
  useEffect(() => {
    if (value === null || value === undefined) { if (text !== "" && Number.isFinite(Number(text))) setText(""); return; }
    if (Number(text) !== value) setText(String(value));
  }, [value]);
  return (
    <input
      id={id}
      type="number"
      inputMode="decimal"
      value={text}
      min={s.minimum}
      max={s.maximum}
      step={s.type === "integer" ? 1 : "any"}
      placeholder={nullable ? "Default" : undefined}
      onChange={(e) => {
        setText(e.target.value);
        if (e.target.value === "") onChange(null);
        else if (Number.isFinite(Number(e.target.value))) onChange(Number(e.target.value));
      }}
    />
  );
}

function Field({ name, schema, value, onChange, required }: {
  name: string; schema: JsonSchema; value: unknown; onChange: (v: unknown) => void; required: boolean;
}) {
  const id = useId();
  const { s, nullable } = resolve(schema);
  const label = s.title ?? name;
  let control;

  if (s.enum) {
    control = (
      <Select
        label={label}
        value={(value as string) ?? ""}
        onChange={onChange}
        options={s.enum.map((v) => ({ value: v, label: ENUM_LABEL[v] ?? v }))}
      />
    );
  } else if (s.type === "array" && s.items?.enum) {
    const chosen = new Set((value as string[] | null) ?? []);
    control = (
      <div className="check-row" role="group" aria-label={label}>
        {s.items.enum.map((v) => (
          <label key={v} className="check">
            <input
              type="checkbox"
              checked={chosen.has(v)}
              onChange={(e) => {
                const next = s.items!.enum!.filter((x) => (x === v ? e.target.checked : chosen.has(x)));
                onChange(next);
              }}
            />
            {ENUM_LABEL[v] ?? v}
          </label>
        ))}
      </div>
    );
  } else if (s.type === "array") {
    control = (
      <ListInput id={id} value={value as string[] | null} onChange={onChange}
                 placeholder={nullable ? "Leave empty for the default" : "Comma-separated"} />
    );
  } else if (s.type === "integer" || s.type === "number") {
    control = <NumberInput id={id} value={value} onChange={onChange} nullable={nullable} s={s} />;
  } else if (s.type === "boolean") {
    control = <Toggle checked={Boolean(value)} onChange={onChange} label={label} />;
  } else if ((s.maxLength ?? 0) > 120) {
    control = <textarea id={id} rows={2} value={(value as string) ?? ""} maxLength={s.maxLength}
                        onChange={(e) => onChange(e.target.value)} />;
  } else {
    control = (
      <input id={id} value={(value as string) ?? ""} maxLength={s.maxLength}
             onChange={(e) => onChange(name === "symbol" ? e.target.value.toUpperCase() : e.target.value)} />
    );
  }

  return (
    <div className="form-field">
      {s.enum || (s.type === "array" && s.items?.enum)
        ? <span className="form-field-label">{label}{required && <span className="req"> *</span>}</span>
        : <label htmlFor={id}>{label}{required && <span className="req"> *</span>}</label>}
      {control}
      {s.description && <QuietNote>{s.description}</QuietNote>}
    </div>
  );
}

export function ParamsForm({ kind, params, onChange }: {
  kind: TaskKind; params: Params; onChange: (next: Params) => void;
}) {
  const props = kind.params_schema.properties ?? {};
  const required = new Set(kind.params_schema.required ?? []);
  const shown = SHOWN_WHEN[kind.name] ?? {};
  const names = Object.keys(props).filter((n) => !shown[n] || shown[n](params));
  if (!names.length) return <QuietNote>This kind has no settings.</QuietNote>;
  return (
    <div className="form-grid">
      {names.map((n) => (
        <Field key={`${kind.name}.${n}`} name={n} schema={props[n]} value={params[n]}
               required={required.has(n)} onChange={(v) => onChange({ ...params, [n]: v })} />
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- schedule

// The zones this app's markets live in, plus whatever the browser is in.
const ZONES = Array.from(new Set([
  "Australia/Sydney", "America/New_York", "Europe/London", "UTC",
  Intl.DateTimeFormat().resolvedOptions().timeZone,
]));

function Weekdays({ value, onChange, label }: { value: number[]; onChange: (v: number[]) => void; label: string }) {
  return (
    <div className="day-picker" role="group" aria-label={label}>
      {WEEKDAYS.map((d, i) => (
        <button
          key={d}
          type="button"
          className={`day${value.includes(i) ? " on" : ""}`}
          aria-pressed={value.includes(i)}
          onClick={() => onChange(value.includes(i) ? value.filter((x) => x !== i) : [...value, i].sort())}
        >
          {d}
        </button>
      ))}
    </div>
  );
}

export function ScheduleEditor({ value, onChange }: { value: Schedule; onChange: (s: Schedule) => void }) {
  const id = useId();
  const zoneOptions = ZONES.map((z) => ({ value: z, label: z.replace("_", " ") }));

  return (
    <div className="form-grid">
      <div className="form-field">
        <span className="form-field-label">How often</span>
        <div className="segmented" role="radiogroup" aria-label="How often">
          {([["weekly_at", "At a set time"], ["interval", "Every few minutes"]] as const).map(([t, l]) => (
            <button
              key={t}
              type="button"
              role="radio"
              aria-checked={value.type === t}
              className={value.type === t ? "on" : ""}
              onClick={() => {
                if (value.type === t) return;
                onChange(t === "weekly_at"
                  ? { type: "weekly_at", time: "09:00", tz: "Australia/Sydney", weekdays: [1, 2, 3, 4, 5] }
                  : { type: "interval", minutes: 30, window: { tz: "America/New_York", start: "09:30", end: "16:30", weekdays: [0, 1, 2, 3, 4] } });
              }}
            >
              {l}
            </button>
          ))}
        </div>
      </div>

      {value.type === "weekly_at" ? (
        <>
          <div className="form-row">
            <div className="form-field">
              <label htmlFor={`${id}-time`}>Time</label>
              <input id={`${id}-time`} type="time" value={value.time}
                     onChange={(e) => onChange({ ...value, time: e.target.value })} />
            </div>
            <div className="form-field">
              <span className="form-field-label">Time zone</span>
              <Select label="Time zone" value={value.tz} options={zoneOptions}
                      onChange={(tz) => onChange({ ...value, tz })} />
            </div>
          </div>
          <div className="form-field">
            <span className="form-field-label">On</span>
            <Weekdays label="Days" value={value.weekdays} onChange={(weekdays) => onChange({ ...value, weekdays })} />
            <QuietNote>
              A US session closes on a Sydney morning, so a job about Monday’s US close runs on a Sydney Tuesday.
            </QuietNote>
          </div>
        </>
      ) : (
        <>
          <div className="form-field">
            <label htmlFor={`${id}-min`}>Every (minutes)</label>
            <input id={`${id}-min`} type="number" min={15} max={10080} step={5} value={value.minutes}
                   onChange={(e) => onChange({ ...value, minutes: Number(e.target.value) })} />
            <QuietNote>At least 15. Every run spends gateway quota shared with the charts.</QuietNote>
          </div>
          <div className="form-field">
            <span className="toggle-line">
              <Toggle
                label="Only during set hours"
                checked={Boolean(value.window)}
                onChange={(on) => onChange({
                  ...value,
                  window: on ? { tz: "America/New_York", start: "09:30", end: "16:30", weekdays: [0, 1, 2, 3, 4] } : null,
                })}
              />
              Only during set hours
            </span>
          </div>
          {value.window && (
            <>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor={`${id}-ws`}>From</label>
                  <input id={`${id}-ws`} type="time" value={value.window.start}
                         onChange={(e) => onChange({ ...value, window: { ...value.window!, start: e.target.value } })} />
                </div>
                <div className="form-field">
                  <label htmlFor={`${id}-we`}>Until</label>
                  <input id={`${id}-we`} type="time" value={value.window.end}
                         onChange={(e) => onChange({ ...value, window: { ...value.window!, end: e.target.value } })} />
                </div>
                <div className="form-field">
                  <span className="form-field-label">Time zone</span>
                  <Select label="Window time zone" value={value.window.tz} options={zoneOptions}
                          onChange={(tz) => onChange({ ...value, window: { ...value.window!, tz } })} />
                </div>
              </div>
              <div className="form-field">
                <span className="form-field-label">On</span>
                <Weekdays label="Window days" value={value.window.weekdays}
                          onChange={(weekdays) => onChange({ ...value, window: { ...value.window!, weekdays } })} />
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}

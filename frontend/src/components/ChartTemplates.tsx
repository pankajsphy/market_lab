import { useCallback, useEffect, useState } from "react";
import { createTemplate, deleteTemplate, fetchTemplates, updateTemplate } from "../api";
import type { ChartTemplate } from "../types";

interface Props {
  /** The card's current setup -- what "Save current" would store. */
  current: {
    ktype: string;
    indicator_ktype: string;
    lookback_days: number;
    indicators: string[];
  };
  onApply: (template: ChartTemplate) => void;
}

// Saved ways of looking at a chart: an interval, a lookback and a set of
// indicators and setups, applied to whatever ticker is on screen.
//
// **A template carries no symbol**, which is the whole point -- it is a way of
// looking, not a thing to look at. Pinning a symbol would make it a saved
// card, and a dashboard tab already is one.
//
// Indicators and setups are one list because the catalog treats them as one:
// `sfp_liquidity_combo` is an id exactly as `ema10` is.
//
// Applying replaces the interval, lookback and indicator selection and
// nothing else. The card's symbol, size and position are its own.
export default function ChartTemplates({ current, onApply }: Props) {
  const [templates, setTemplates] = useState<ChartTemplate[]>([]);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setTemplates(await fetchTemplates());
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  const save = async (overwriteId?: string) => {
    const trimmed = name.trim();
    if (!trimmed && !overwriteId) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      if (overwriteId) {
        await updateTemplate(overwriteId, current);
        setNote("Overwritten with this chart's setup.");
      } else {
        await createTemplate({ id: crypto.randomUUID(), name: trimmed, ...current });
        setName("");
        setNote(`Saved “${trimmed}” — ${current.indicators.length} indicators.`);
      }
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (template: ChartTemplate) => {
    setBusy(true);
    setError(null);
    try {
      await deleteTemplate(template.id);
      await load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="template-anchor">
      <button
        type="button"
        className={open ? "active" : undefined}
        onClick={() => setOpen((prev) => !prev)}
        title="Save and apply chart templates"
      >
        Templates
      </button>

      {open && (
        <>
          <div className="popover-backdrop" onClick={() => setOpen(false)} />
          <div className="template-drawer">
            <div className="template-save">
              <input
                value={name}
                placeholder="Name this setup…"
                maxLength={60}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void save();
                }}
              />
              <button type="button" disabled={busy || !name.trim()} onClick={() => void save()}>
                Save current
              </button>
            </div>

            <p className="hint">
              {current.ktype} · {current.lookback_days}d · {current.indicators.length} indicators.
              A template carries no ticker — apply it to whatever you're looking at.
            </p>

            {error && <p className="error">{error}</p>}
            {note && <p className="hint">{note}</p>}

            {templates.length === 0 && (
              <p className="hint">Nothing saved yet. Set a chart up, then name it above.</p>
            )}

            <ul className="template-list">
              {templates.map((template) => (
                <li key={template.id}>
                  <button
                    type="button"
                    className="template-apply"
                    disabled={busy}
                    onClick={() => {
                      onApply(template);
                      setOpen(false);
                    }}
                    title={`${template.ktype} · ${template.lookback_days}d · ${template.indicators.length} indicators`}
                  >
                    {template.name}
                  </button>
                  <span className="hint">
                    {template.ktype} · {template.indicators.length}
                    {/* A template outlives the catalog it was saved against,
                        and the renderer drops unknown ids silently -- so the
                        count that will not draw is said out loud. */}
                    {template.unknown_ids.length > 0 &&
                      ` · ${template.unknown_ids.length} no longer exist`}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    title="Overwrite with this chart's current setup"
                    onClick={() => void save(template.id)}
                  >
                    ⟳
                  </button>
                  <button type="button" disabled={busy} onClick={() => void remove(template)}>
                    ✕
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </>
      )}
    </div>
  );
}

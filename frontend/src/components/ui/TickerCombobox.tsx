import { useId, useMemo, useRef, useState, type KeyboardEvent } from "react";

// A ticker field with a suggestion list a keyboard can use.
//
// Built to the WAI-ARIA 1.2 combobox pattern rather than on a library
// primitive, because Radix has no combobox. The defining choice of that
// pattern is that focus never leaves the input: the list is navigated by
// moving `aria-activedescendant`, so typing, arrowing and choosing are one
// continuous interaction and a screen reader announces the highlighted
// option as it moves.
//
// The previous version rendered the list as plain <li>s with mouse handlers
// only -- the list was unreachable from the keyboard and invisible to
// assistive technology. An external review flagged it.
//
// Free text always wins. The list is a shortcut, never a restriction:
// pressing Enter on something typed that matches nothing commits what was
// typed.

export type TickerSuggestion = { ticker: string; group?: string; hint?: string };

export default function TickerCombobox({
  value, onChange, onCommit, suggestions, id, placeholder, label,
}: {
  value: string;
  onChange: (value: string) => void;
  /** Called on an unambiguous choice -- picked from the list, or Enter. */
  onCommit?: (value: string) => void;
  suggestions: TickerSuggestion[];
  id?: string;
  placeholder?: string;
  /** Accessible name, when there is no visible <label htmlFor>. */
  label?: string;
}) {
  const autoId = useId();
  const inputId = id ?? `${autoId}-input`;
  const listId = `${autoId}-list`;
  const [open, setOpen] = useState(false);
  // Browsing (opened by focus or the arrow) shows everything; typing filters.
  // One list cannot serve both: falling back to everything when a filter came
  // up empty made the list reappear one keystroke too late.
  const [filtering, setFiltering] = useState(false);
  const [active, setActive] = useState(-1);
  const inputRef = useRef<HTMLInputElement>(null);

  const visible = useMemo(() => {
    const typed = value.trim().toLowerCase();
    if (!filtering || !typed) return suggestions;
    return suggestions.filter((s) => s.ticker.toLowerCase().includes(typed));
  }, [suggestions, value, filtering]);

  const showing = open && visible.length > 0;
  const optionId = (i: number) => `${autoId}-opt-${i}`;

  const choose = (ticker: string) => {
    onChange(ticker);
    setOpen(false);
    setActive(-1);
    onCommit?.(ticker);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        if (!showing) { setFiltering(false); setOpen(true); setActive(0); return; }
        setActive((i) => Math.min(i + 1, visible.length - 1));
        return;
      case "ArrowUp":
        e.preventDefault();
        if (!showing) return;
        setActive((i) => Math.max(i - 1, 0));
        return;
      case "Home":
        if (showing) { e.preventDefault(); setActive(0); }
        return;
      case "End":
        if (showing) { e.preventDefault(); setActive(visible.length - 1); }
        return;
      case "Enter":
        if (showing && active >= 0 && visible[active]) {
          e.preventDefault();
          choose(visible[active].ticker);
        } else if (value.trim()) {
          setOpen(false);
          onCommit?.(value.trim());
        }
        return;
      case "Escape":
        if (showing) { e.preventDefault(); setOpen(false); setActive(-1); }
        return;
      case "Tab":
        setOpen(false);
        return;
    }
  };

  // Group headers are rendered between options without being options
  // themselves, so arrowing never lands on one.
  let lastGroup: string | undefined;

  return (
    <div className="combobox">
      <div className="combobox-row">
        <input
          ref={inputRef}
          id={inputId}
          className="input"
          role="combobox"
          aria-expanded={showing}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showing && active >= 0 ? optionId(active) : undefined}
          aria-label={label}
          autoComplete="off"
          spellCheck={false}
          value={value}
          placeholder={placeholder}
          onChange={(e) => {
            onChange(e.target.value);
            setFiltering(true);
            setOpen(true);
            setActive(-1);
          }}
          onFocus={() => { setFiltering(false); setOpen(true); }}
          // Delayed so a click on an option lands before the list closes.
          onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          onKeyDown={onKeyDown}
        />
        {suggestions.length > 0 && (
          <button
            type="button"
            className="combobox-toggle"
            tabIndex={-1}
            aria-label="Show suggestions"
            onMouseDown={(e) => {
              // Keep focus in the input -- the pattern's one rule.
              e.preventDefault();
              if (showing) { setOpen(false); return; }
              setFiltering(false);
              setOpen(true);
              inputRef.current?.focus();
            }}
          >
            ▾
          </button>
        )}
      </div>
      <ul id={listId} role="listbox" className="combobox-list" hidden={!showing}>
        {visible.map((s, i) => {
          const header = s.group && s.group !== lastGroup ? s.group : null;
          lastGroup = s.group;
          return (
            <li key={`${s.group ?? ""}:${s.ticker}`} role="presentation">
              {header && <div className="combobox-group" role="presentation">{header}</div>}
              <div
                id={optionId(i)}
                role="option"
                aria-selected={i === active}
                className="combobox-option"
                onMouseDown={(e) => { e.preventDefault(); choose(s.ticker); }}
                onMouseEnter={() => setActive(i)}
              >
                {s.ticker}
                {s.hint && <span className="hint">{s.hint}</span>}
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

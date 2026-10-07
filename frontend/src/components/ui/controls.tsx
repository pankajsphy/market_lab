import { Dialog as RDialog, Select as RSelect, Switch as RSwitch, Toast as RToast, Tooltip as RTooltip } from "radix-ui";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

// Controls with real behaviour -- focus management, keyboard handling, ARIA
// state -- come from Radix Primitives, which render no styling of their own
// and so take the token CSS directly. Hand-rolling these is where this
// codebase has already gone wrong: tabs that were clickable divs, a
// suggestion list only a mouse could reach.

// ------------------------------------------------------------------ switch

export function Toggle({
  checked, onChange, label, disabled,
}: { checked: boolean; onChange: (next: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <RSwitch.Root
      className="switch"
      checked={checked}
      onCheckedChange={onChange}
      disabled={disabled}
      aria-label={label}
    >
      <RSwitch.Thumb className="switch-thumb" />
    </RSwitch.Root>
  );
}

// ------------------------------------------------------------------ select

export type SelectOption = { value: string; label: ReactNode };

export function Select({
  value, onChange, options, label, placeholder, groups,
}: {
  value: string;
  onChange: (value: string) => void;
  options?: SelectOption[];
  /** Grouped alternative to `options`. */
  groups?: { label: string; options: SelectOption[] }[];
  label: string;
  placeholder?: string;
}) {
  const item = (o: SelectOption) => (
    <RSelect.Item key={o.value} value={o.value} className="select-item">
      <RSelect.ItemIndicator className="select-item-indicator">✓</RSelect.ItemIndicator>
      <RSelect.ItemText>{o.label}</RSelect.ItemText>
    </RSelect.Item>
  );
  return (
    <RSelect.Root value={value || undefined} onValueChange={onChange}>
      <RSelect.Trigger className="select-trigger" aria-label={label}>
        <RSelect.Value placeholder={placeholder ?? "Choose…"} />
        <RSelect.Icon aria-hidden="true">▾</RSelect.Icon>
      </RSelect.Trigger>
      <RSelect.Portal>
        <RSelect.Content className="select-content" position="popper" sideOffset={4}>
          <RSelect.Viewport className="select-viewport">
            {options?.map(item)}
            {groups?.map((g) => (
              <RSelect.Group key={g.label}>
                <RSelect.Label className="select-label">{g.label}</RSelect.Label>
                {g.options.map(item)}
              </RSelect.Group>
            ))}
          </RSelect.Viewport>
        </RSelect.Content>
      </RSelect.Portal>
    </RSelect.Root>
  );
}

// ----------------------------------------------------------------- tooltip

export function Tip({ content, children }: { content: ReactNode; children: ReactNode }) {
  return (
    <RTooltip.Root>
      <RTooltip.Trigger asChild>{children}</RTooltip.Trigger>
      <RTooltip.Portal>
        <RTooltip.Content className="tooltip-content" sideOffset={6}>
          {content}
        </RTooltip.Content>
      </RTooltip.Portal>
    </RTooltip.Root>
  );
}

// ------------------------------------------------------------------ dialog

export function Dialog({
  open, onOpenChange, title, description, children, trigger,
}: {
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  trigger?: ReactNode;
  children: ReactNode;
}) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      {trigger && <RDialog.Trigger asChild>{trigger}</RDialog.Trigger>}
      <RDialog.Portal>
        <RDialog.Overlay className="dialog-overlay" />
        <RDialog.Content className="dialog-content">
          <RDialog.Title className="dialog-title">{title}</RDialog.Title>
          {description ? (
            <RDialog.Description className="dialog-description">{description}</RDialog.Description>
          ) : (
            // Radix warns without one; an empty, hidden description is honest
            // where the title already says everything.
            <RDialog.Description className="dialog-description" hidden />
          )}
          {children}
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}

export const DialogClose = RDialog.Close;

// ------------------------------------------------------------------- toast

type ToastItem = { id: number; message: ReactNode; tone?: "bad" };
const ToastContext = createContext<(message: ReactNode, tone?: "bad") => void>(() => {});

/** A single toast region for the whole app. `useToast()` posts to it. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const push = useCallback((message: ReactNode, tone?: "bad") => {
    setItems((list) => [...list, { id: Date.now() + Math.random(), message, tone }]);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      <RToast.Provider duration={6000} swipeDirection="down">
        <RTooltip.Provider delayDuration={300}>{children}</RTooltip.Provider>
        {items.map((t) => (
          <RToast.Root
            key={t.id}
            className={`toast-root${t.tone ? ` ${t.tone}` : ""}`}
            onOpenChange={(open) => {
              if (!open) setItems((list) => list.filter((x) => x.id !== t.id));
            }}
          >
            <RToast.Description>{t.message}</RToast.Description>
          </RToast.Root>
        ))}
        <RToast.Viewport className="toast-viewport" />
      </RToast.Provider>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}

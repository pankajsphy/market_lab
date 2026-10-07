import type { ReactNode } from "react";

// The plain building blocks: no behaviour beyond rendering, so no library.
// Patterns from cs_alerts -- flat panels split by hairlines, micro-labels over
// large figures, status as a tinted pill -- with every colour from tokens.css.

type Children = { children?: ReactNode };

// ------------------------------------------------------------ status tones

export type Tone = "good" | "bad" | "warn" | "info" | "neutral";

/** One place that decides what colour a state is.
 *
 *  The backend has many more states than there are colours, and letting each
 *  component pick its own tint is how "failed" ends up red on one page and
 *  amber on the next. Unknown states fall to neutral rather than guessing. */
export function toneOf(state: string | null | undefined): Tone {
  switch ((state ?? "").toLowerCase()) {
    case "succeeded": case "success": case "healthy": case "held": case "ok":
    case "connected": case "done": case "evaluated": case "resolved": case "fresh":
      return "good";
    case "failed": case "error": case "breach": case "breached": case "open":
    case "invalidated": case "disconnected": case "unavailable":
      return "bad";
    case "insufficient_data": case "stale": case "warning": case "pending":
    case "needs_review": case "uncertain": case "thin":
      return "warn";
    case "running": case "queued": case "info": case "dry_run":
      return "info";
    default:
      return "neutral";
  }
}

export function Badge({ tone, children, dot = true }: { tone?: Tone; dot?: boolean } & Children) {
  const t = tone ?? "neutral";
  return <span className={`badge ${t === "neutral" ? "" : t}${dot ? "" : " plain"}`}>{children}</span>;
}

/** A badge for a backend state string, with the label made readable. */
export function StateBadge({ state, label }: { state: string | null | undefined; label?: string }) {
  const text = label ?? (state ? state.replace(/_/g, " ") : "—");
  return <Badge tone={toneOf(state)}>{text}</Badge>;
}

// ------------------------------------------------------------- page header

export function PageHeader({
  eyebrow, title, subtitle, actions, back,
}: {
  eyebrow?: string;
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  back?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        {back}
        {eyebrow && <p className="eyebrow">{eyebrow}</p>}
        <h1 className="page-title">{title}</h1>
        {subtitle && <p className="page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="button-row">{actions}</div>}
    </header>
  );
}

export function Page({ children }: Children) {
  return <div className="page">{children}</div>;
}

// ----------------------------------------------------------------- panels

export function Panel({
  title, subtitle, actions, children, className,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  className?: string;
} & Children) {
  return (
    <section className={`panel${className ? ` ${className}` : ""}`}>
      {(title || actions) && (
        <div className="panel-head">
          <div>
            {title && <h2>{title}</h2>}
            {subtitle && <p>{subtitle}</p>}
          </div>
          {actions && <div className="button-row">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

/** A hairline-separated block inside a Panel. */
export function Section({ title, children }: { title?: ReactNode } & Children) {
  return (
    <div className="section">
      {title && <h3>{title}</h3>}
      {children}
    </div>
  );
}

// ------------------------------------------------------------------ stats

export function Stat({
  label, value, caption, tone,
}: { label: ReactNode; value: ReactNode; caption?: ReactNode; tone?: Tone }) {
  return (
    <div className={`stat${tone && tone !== "neutral" ? ` ${tone}` : ""}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {caption && <div className="stat-caption">{caption}</div>}
    </div>
  );
}

export function StatRow({ children }: Children) {
  return <div className="stat-row">{children}</div>;
}

/** Current / baseline / threshold -- the standard three-figure comparison. */
export function MetricTriple({ items }: { items: { label: ReactNode; value: ReactNode; caption?: ReactNode }[] }) {
  return (
    <div className="metric-triple">
      {items.map((item, i) => (
        <div key={i}>
          <div className="stat-label">{item.label}</div>
          <div className="stat-value">{item.value}</div>
          {item.caption && <div className="stat-caption">{item.caption}</div>}
        </div>
      ))}
    </div>
  );
}

// ------------------------------------------------------------------- text

export function DefinitionList({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="def-list">
      {items.map(([term, detail], i) => (
        <div key={i} style={{ display: "contents" }}>
          <dt>{term}</dt>
          <dd>{detail}</dd>
        </div>
      ))}
    </dl>
  );
}

/** The caveat under a control. Used constantly, deliberately quiet. */
export function QuietNote({ children }: Children) {
  return <p className="quiet-note">{children}</p>;
}

export function Callout({ tone, children }: { tone?: Exclude<Tone, "neutral"> } & Children) {
  return <div className={`callout${tone ? ` ${tone}` : ""}`} role={tone === "bad" ? "alert" : undefined}>{children}</div>;
}

export function PullQuote({ label, children }: { label?: string } & Children) {
  return (
    <div className="pull-quote">
      {label && <div className="eyebrow">{label}</div>}
      {children}
    </div>
  );
}

export function EmptyState({
  symbol = "✧", title, children,
}: { symbol?: string; title?: ReactNode } & Children) {
  return (
    <div className="empty-state">
      <span className="empty-symbol" aria-hidden="true">{symbol}</span>
      {title && <h3>{title}</h3>}
      {children}
    </div>
  );
}

/** Raw evidence, folded rather than hidden. */
export function Evidence({ summary, data, open }: { summary: ReactNode; data: unknown; open?: boolean }) {
  const text = typeof data === "string" ? data : JSON.stringify(data, null, 2);
  return (
    <details className="evidence" open={open}>
      <summary>{summary}</summary>
      <pre>{text}</pre>
    </details>
  );
}

// ----------------------------------------------------------------- tables

/** A horizontally scrollable table region a keyboard can reach. */
export function DataTable({ label, children }: { label: string } & Children) {
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={label}>
      <table className="ui-table">{children}</table>
    </div>
  );
}

/** The two-line cell: the thing, and what you need to know about it. */
export function Cell2({ main, sub }: { main: ReactNode; sub?: ReactNode }) {
  return (
    <>
      <span className="cell-main">{main}</span>
      {sub && <span className="cell-sub">{sub}</span>}
    </>
  );
}

// ---------------------------------------------------------------- numbers

/** "—" is the one null, everywhere. */
export const DASH = "—";

export function fmtNumber(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  return value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

export function fmtWhen(value: string | null | undefined): string {
  if (!value) return DASH;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

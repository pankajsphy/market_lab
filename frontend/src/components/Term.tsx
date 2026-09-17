import { define } from "../glossary";

interface Props {
  /** The label to show. Also the glossary key, matched case-insensitively. */
  children: string;
  /** Override the looked-up definition, for a one-off. */
  hint?: string;
}

// A column label with its definition attached.
//
// Renders the tooltip from CSS on hover *and* focus, and keeps the native
// `title` as a fallback — so it works for a mouse, for a keyboard, and for
// anything that reads the attribute instead of the stylesheet.
//
// A term with no definition renders as plain text rather than a dead
// affordance: a dotted underline that explains nothing is worse than none.
export default function Term({ children, hint }: Props) {
  const definition = hint ?? define(children);
  if (!definition) return <>{children}</>;

  return (
    <span className="term" tabIndex={0} title={definition} data-definition={definition}>
      {children}
    </span>
  );
}

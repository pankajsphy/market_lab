import { useMemo } from "react";
import TickerCombobox from "./ui/TickerCombobox";
import { useOpenTickers } from "../useOpenTickers";

interface Props {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  // Set by the caller and paired with a sibling <label htmlFor>. This
  // component must NOT be nested inside a <label> -- see the note below.
  id?: string;
  // Called instead of `onChange` when a ticker is picked from the list.
  // Picking from the list is an unambiguous choice, so the caller can act
  // on it straight away rather than waiting for the form to be submitted
  // -- unlike typed text, which is still mid-edit on every keystroke.
  onCommit?: (value: string) => void;
}

// A free-text symbol input with a dropdown of tickers you hold an open
// position in. The behaviour now lives in TickerCombobox, which implements
// the ARIA combobox pattern -- the previous dropdown here was plain <li>s
// with mouse handlers, unreachable from the keyboard and invisible to screen
// readers. This wrapper keeps the props every caller already passes.
//
// Free text still always works: the list is a shortcut, never a restriction.
// It is still safe to pair with a sibling <label htmlFor>; it must still not
// be rendered inside a <label>, which would re-target option clicks to the
// input.
export default function SymbolInput({ value, onChange, placeholder, id, onCommit }: Props) {
  const openTickers = useOpenTickers();
  const suggestions = useMemo(
    () => openTickers.map((ticker) => ({ ticker, group: "Open positions" })),
    [openTickers],
  );
  return (
    <div className="symbol-input">
      <TickerCombobox
        id={id}
        value={value}
        onChange={onChange}
        onCommit={onCommit}
        placeholder={placeholder}
        suggestions={suggestions}
        label={id ? undefined : "Ticker"}
      />
    </div>
  );
}

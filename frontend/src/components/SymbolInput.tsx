import { useState } from "react";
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

// A free-text symbol input with a custom dropdown of tickers you
// currently hold an open position in. Built by hand (not the native
// <input list>/<datalist> combo) because datalist's dropdown affordance
// is inconsistent/invisible across browsers (Safari in particular) --
// this guarantees an actual clickable, visible list. Typing anything not
// in the list still works fine; the list is a shortcut, not a restriction.
//
// Deliberately no document-level event listener for "click outside to
// close" -- this component sits on the same page as the Plotly chart,
// which does a lot of its own mouse-event handling (hover crosshair,
// click-to-draw, drag-to-resize shapes) outside React's control. A global
// mousedown listener risks racing/interfering with that. Instead this
// uses the standard onBlur (close) + onMouseDown+preventDefault (stop the
// input from blurring when clicking the toggle/an option) combobox
// pattern, which only ever touches this component's own elements.
//
// IMPORTANT: never render this inside a <label>. A <label> forwards every
// click inside it to its labeled control, so clicks on a dropdown option
// get re-targeted to the <input> and the option is never selected -- the
// onMouseDown+preventDefault below stops the focus shift but can't stop the
// label's own activation behavior. Pair it with a sibling <label htmlFor>
// instead (see App.tsx). The sibling <select> fields nearby can safely use
// the label-wraps-control pattern because they have no nested popup.
export default function SymbolInput({ value, onChange, placeholder, id, onCommit }: Props) {
  const openTickers = useOpenTickers();
  const [isOpen, setIsOpen] = useState(false);
  // "browse" (opened via the arrow) shows every open position regardless of
  // what's typed; "filter" (opened by typing) narrows to matches. Kept
  // separate because a single list can't serve both: falling back to the
  // full list whenever the filter came up empty meant typing one character
  // too many made the entire list reappear, which read as the dropdown
  // ignoring what you were typing.
  const [mode, setMode] = useState<"filter" | "browse">("browse");

  const typed = value.trim().toLowerCase();
  const visible =
    mode === "browse" || !typed
      ? openTickers
      : openTickers.filter((t) => t.toLowerCase().includes(typed));

  // What's actually on screen -- `isOpen` alone isn't enough, since an
  // open dropdown with nothing matching renders no list at all.
  const isShowing = isOpen && visible.length > 0;

  const selectTicker = (ticker: string) => {
    onChange(ticker);
    setIsOpen(false);
    onCommit?.(ticker);
  };

  return (
    <div className="symbol-input">
      <div className="symbol-input-row">
        <input
          id={id}
          value={value}
          onChange={(event) => {
            onChange(event.target.value);
            setMode("filter");
            setIsOpen(true);
          }}
          onFocus={() => {
            setMode("browse");
            setIsOpen(true);
          }}
          onBlur={() => {
            // Delayed so a mousedown on the toggle/an option (below) has
            // already had a chance to preventDefault this blur.
            window.setTimeout(() => setIsOpen(false), 150);
          }}
          placeholder={placeholder}
        />
        {openTickers.length > 0 && (
          <button
            type="button"
            className="symbol-input-toggle"
            onMouseDown={(event) => {
              // Keeps focus on the input instead of the button, so the
              // input's onBlur above never fires for this click.
              event.preventDefault();
              // Driven by what's on screen, not by `isOpen`: after typing
              // something with no matches, `isOpen` is already true while
              // the list is empty, so blindly flipping it just closed an
              // invisible dropdown and read as the arrow doing nothing.
              if (isShowing) {
                setIsOpen(false);
              } else {
                setMode("browse");
                setIsOpen(true);
              }
            }}
            aria-label="Show open positions"
          >
            ▾
          </button>
        )}
      </div>
      {isShowing && (
        <ul className="symbol-input-dropdown">
          {visible.map((ticker) => (
            <li
              key={ticker}
              onMouseDown={(event) => {
                event.preventDefault();
                selectTicker(ticker);
              }}
            >
              {ticker}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

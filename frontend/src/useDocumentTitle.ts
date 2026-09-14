import { useEffect } from "react";

/** What every tab ends with, so a market_lab tab is recognisable among others. */
const SUFFIX = "market_lab";

/**
 * Set the browser tab's title for as long as this component is mounted.
 *
 * The distinguishing part goes **first**. Browser tabs truncate from the
 * right and get narrow fast once several are open, so "ZIP.AX · 15min" has to
 * lead — a tab reading "market_lab —" for the first twelve characters is the
 * problem this exists to fix, and three open charts all showed exactly that.
 *
 * Pass `null` while the page is still loading rather than a placeholder: the
 * title then stays as it was instead of flashing "Loading" into the tab and
 * into the browser's history entry for the page.
 */
export function useDocumentTitle(title: string | null) {
  useEffect(() => {
    if (!title) return;
    const previous = document.title;
    document.title = `${title} · ${SUFFIX}`;
    // Restored on unmount so navigating away from a chart cannot leave its
    // ticker sitting on whatever page comes next.
    return () => {
      document.title = previous;
    };
  }, [title]);
}

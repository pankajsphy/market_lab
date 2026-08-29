import { useState } from "react";

// Shared click-to-sort logic for the Holdings and Transactions tables.
// `getValue` pulls the sortable value for a given column key off a row --
// nulls (e.g. a Closed holding's "--" price cells) always sort last,
// regardless of direction, so flipping the arrow never buries real values
// under a wall of blanks.
export function useSort<T, K extends string>(rows: T[], getValue: (row: T, key: K) => string | number | null, defaultKey: K) {
  const [sortKey, setSortKey] = useState<K>(defaultKey);
  const [sortDir, setSortDir] = useState<1 | -1>(1);

  const handleSort = (key: K) => {
    if (key === sortKey) {
      setSortDir((d) => (d === 1 ? -1 : 1));
    } else {
      setSortKey(key);
      setSortDir(1);
    }
  };

  const sorted = [...rows].sort((a, b) => {
    const av = getValue(a, sortKey);
    const bv = getValue(b, sortKey);
    if (av === null && bv === null) return 0;
    if (av === null) return 1;
    if (bv === null) return -1;
    if (typeof av === "string" && typeof bv === "string") return sortDir * av.localeCompare(bv);
    return sortDir * ((av as number) - (bv as number));
  });

  return { sorted, sortKey, sortDir, handleSort };
}

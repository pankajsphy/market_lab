interface Props<K extends string> {
  columns: { key: K; label: string }[];
  sortKey: K;
  sortDir: 1 | -1;
  onSort: (key: K) => void;
}

// Renders one <th> per column, clickable to sort by it (see `useSort`) --
// used by both the Holdings and Transactions tables.
export default function SortableHeader<K extends string>({ columns, sortKey, sortDir, onSort }: Props<K>) {
  return (
    <>
      {columns.map((col) => (
        <th key={col.key} className="sortable-header" onClick={() => onSort(col.key)}>
          {col.label}
          {sortKey === col.key ? (sortDir === 1 ? " ▲" : " ▼") : ""}
        </th>
      ))}
    </>
  );
}

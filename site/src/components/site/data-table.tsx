export type Column = { key: string; label: string; align?: "left" | "right" };

/** A table that scrolls sideways inside its own box and never widens the page. */
export function DataTable({ columns, rows, caption, oursKey }: {
  columns: Column[];
  rows: Record<string, string>[];
  caption: string;
  highlightFirstCol?: boolean;
  /** Rows whose first cell starts with this text are highlighted. */
  oursKey?: string;
}) {
  return (
    <div className="tbl" data-reveal role="region" aria-label={caption} tabIndex={0}>
      <table>
        <caption>{caption}</caption>
        <thead><tr>{columns.map((c) => <th key={c.key} scope="col" className={c.align === "right" ? "num" : undefined}>{c.label}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className={oursKey && (row[columns[0].key] ?? "").startsWith(oursKey) ? "ours" : undefined}>
              {columns.map((c) => <td key={c.key} className={c.align === "right" ? "num" : undefined}>{row[c.key]}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

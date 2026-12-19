import { barWidth } from "@/lib/bars";

export type BarRow = {
  label: string;
  value: number;
  /** Text shown at the end of the bar, e.g. "53.4%". */
  display: string;
  note?: string;
  /** Marks our own rows in the accent colour. */
  ours?: boolean;
  /** A second, muted bar under the first, for head-to-head rows. */
  other?: { label: string; value: number; display: string };
};

/** Horizontal bars. Inline widths keep the server-rendered bars visible without JavaScript; <Motion/> animates them when available. */
export function BarList({ rows, max = 100, caption }: { rows: BarRow[]; max?: number; caption: string }) {
  return (
    <figure className="bars" data-reveal>
      <h4>{caption}</h4>
      {rows.map((r) => (
        <div key={r.label}>
          <div className={`bar-row${r.ours ? " ours" : ""}`}>
            <span title={r.label}>{r.label}{r.note ? <small>{r.note}</small> : null}</span>
            <span className="bar-track" aria-hidden="true"><span className="bar-fill" style={{ width: `${barWidth(r.value, max).toFixed(2)}%`, "--w": `${barWidth(r.value, max).toFixed(2)}%` } as React.CSSProperties} /></span>
            <b>{r.display}</b>
          </div>
          {r.other ? (
            <div className="bar-row bar-row--other">
              <span title={r.other.label}>{r.other.label}</span>
              <span className="bar-track" aria-hidden="true"><span className="bar-fill" style={{ width: `${barWidth(r.other.value, max).toFixed(2)}%`, "--w": `${barWidth(r.other.value, max).toFixed(2)}%` } as React.CSSProperties} /></span>
              <b>{r.other.display}</b>
            </div>
          ) : null}
        </div>
      ))}
    </figure>
  );
}

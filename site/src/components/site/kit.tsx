// Server-rendered building blocks shared by every page. Markup and class names match redesign.css.
import type { ReactNode } from "react";

export const Eyebrow = ({ children }: { children: ReactNode }) => <span className="eyebrow">{children}</span>;
export const Serif = ({ children }: { children: ReactNode }) => <span className="serif">{children}</span>;

export function PageHero({ eyebrow, title, intro, meta, wide }: { eyebrow: string; title: ReactNode; intro: ReactNode; meta?: ReactNode; wide?: boolean }) {
  return (
    <header className={`phero${wide ? " phero--wide" : ""}`}>
      <Eyebrow>{eyebrow}</Eyebrow>
      <h1>{title}</h1>
      <p>{intro}</p>
      {meta ? <div className="phero__meta">{meta}</div> : null}
    </header>
  );
}

export function Shead({ eyebrow, title, intro }: { eyebrow: string; title: ReactNode; intro?: ReactNode }) {
  return (
    <div className="shead" data-reveal>
      <Eyebrow>{eyebrow}</Eyebrow>
      <h2>{title}</h2>
      {intro ? <p>{intro}</p> : null}
    </div>
  );
}

export const Section = ({ id, className = "", children }: { id?: string; className?: string; children: ReactNode }) => (
  <section id={id} className={`section ${className}`.trim()}>{children}</section>
);

export const Chip = ({ children, tone, href }: { children: ReactNode; tone?: "stamp" | "ok"; href?: string }) =>
  href ? <a className={`chip${tone ? ` chip--${tone}` : ""}`} href={href} rel="noopener">{children}</a> : <span className={`chip${tone ? ` chip--${tone}` : ""}`}>{children}</span>;

export type Stat = { value: string; label: string; sub?: string };
export function Stats({ items }: { items: readonly Stat[] }) {
  return (
    <div className="stats">
      {items.map((s, i) => {
        const countable = /^[\d,.]+%?$/.test(s.value);
        return (
          <div className="stat" data-reveal style={{ "--i": i } as React.CSSProperties} key={s.label}>
            <b {...(countable ? { "data-count": s.value.replace("%", ""), "data-suffix": s.value.endsWith("%") ? "%" : undefined } : {})}>{s.value}</b>
            <span>{s.label}</span>
            {s.sub ? <small>{s.sub}</small> : null}
          </div>
        );
      })}
    </div>
  );
}

export type BarRowData = { label: string; note?: string; v: number; display: string; ours?: boolean };
export function Bars({ title, rows, max }: { title: string; rows: BarRowData[]; max?: number }) {
  const m = max ?? Math.max(...rows.map((r) => r.v));
  return (
    <div className="bars" data-reveal>
      <h4>{title}</h4>
      {rows.map((r) => (
        <div className={`bar-row${r.ours ? " ours" : ""}`} key={r.label}>
          <span>{r.label}{r.note ? <small>{r.note}</small> : null}</span>
          <span className="bar-track"><span className="bar-fill" style={{ width: `${Math.max(1.5, (r.v / m) * 100).toFixed(1)}%`, "--w": `${Math.max(1.5, (r.v / m) * 100).toFixed(1)}%` } as React.CSSProperties} /></span>
          <b>{r.display}</b>
        </div>
      ))}
    </div>
  );
}

const numeric = (v: string) => /^[\s$+\-]?[\d.,]+[%xspm]*(\s|$|\[|\(|\/)/.test(v);
export function DataTable({ caption, columns, rows, ours = /aletheore/i }: { caption: string; columns: readonly string[]; rows: readonly (readonly string[])[]; ours?: RegExp }) {
  const num = columns.map((_, i) => i > 0 && rows.every((r) => numeric(String(r[i]))));
  return (
    <div className="tbl" data-reveal role="region" tabIndex={0} aria-label={caption}>
      <table>
        <caption>{caption}</caption>
        <thead><tr>{columns.map((c, i) => <th scope="col" key={c + i} className={num[i] ? "num" : undefined}>{c}</th>)}</tr></thead>
        <tbody>{rows.map((r, ri) => <tr key={ri} className={ours.test(r[0]) ? "ours" : undefined}>{r.map((c, i) => <td key={i} className={num[i] ? "num" : undefined}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

export const Notes = ({ items }: { items: readonly string[] }) => (
  <ul className="notes" data-reveal>{items.map((n) => <li key={n}>{n}</li>)}</ul>
);

export const Callout = ({ title, children }: { title: string; children: ReactNode }) => (
  <div className="callout" data-reveal><b>{title}</b><p>{children}</p></div>
);

/** A dark code block with a copy button (wired by <Motion/>). */
export const CopyPre = ({ code }: { code: string }) => (
  <div className="copy"><pre className="code"><code>{code}</code></pre><button type="button" data-copy={code}>Copy</button></div>
);

export const Small = ({ children }: { children: ReactNode }) => <p className="small">{children}</p>;

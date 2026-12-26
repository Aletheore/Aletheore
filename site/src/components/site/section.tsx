import type { ReactNode } from "react";

export function Section({ id, eyebrow, title, intro, children, className = "" }: { id?: string; eyebrow?: string; title: ReactNode; intro?: ReactNode; children?: ReactNode; className?: string }) {
  const titleId = id ? `${id}-title` : undefined;
  return (
    <section id={id} aria-labelledby={titleId} className={`section ${className}`.trim()}>
      <div className="shead" data-reveal>
        {eyebrow ? <span className="eyebrow">{eyebrow}</span> : null}
        <h2 id={titleId}>{title}</h2>
        {intro ? <p>{intro}</p> : null}
      </div>
      {children}
    </section>
  );
}

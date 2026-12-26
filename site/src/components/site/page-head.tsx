import type { ReactNode } from "react";

/** Page header in the redesign's style. `title` may contain a <span className="serif"> for the one italic word. */
export function PageHead({ eyebrow, title, children, wide = false }: { eyebrow: string; title: ReactNode; children?: ReactNode; centered?: boolean; wide?: boolean }) {
  return (
    <header className={`phero${wide ? " phero--wide" : ""}`}>
      <span className="eyebrow">{eyebrow}</span>
      <h1>{title}</h1>
      {children ? <div className="phero__intro">{children}</div> : null}
    </header>
  );
}

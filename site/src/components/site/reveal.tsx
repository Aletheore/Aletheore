import type { CSSProperties, ReactNode } from "react";

/** Fades and lifts its children in once, when they first scroll into view (wired by <Motion/>; visible without script). */
export function Reveal({ children, className, delay = 0 }: { children: ReactNode; className?: string; delay?: number }) {
  return <div className={className} data-reveal style={{ "--i": delay / 70 } as CSSProperties}>{children}</div>;
}

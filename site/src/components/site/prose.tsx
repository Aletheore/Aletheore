import type { ReactNode } from "react";

export const Prose = ({ children }: { children: ReactNode; className?: string }) => <p className="small" style={{ fontSize: "1rem", color: "var(--muted)" }}>{children}</p>;

export function Callout({ title, children, tone = "plain" }: { title: string; children: ReactNode; tone?: "plain" | "warn" }) {
  return <div className={`callout${tone === "warn" ? " callout--warn" : ""}`} data-reveal><b>{title}</b><div>{children}</div></div>;
}

export const FreshBadge = () => <span className="chip chip--stamp" style={{ marginLeft: ".5rem", padding: ".1rem .5rem", fontSize: ".6rem" }}>new</span>;

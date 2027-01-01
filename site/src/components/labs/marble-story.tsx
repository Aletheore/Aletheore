"use client";
// Three lines over one painting: scrolling cuts the mountain into steps of white marble.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { clamp, onFrame } from "@/lib/motion";
import { MountainScene } from "./mountain-scene";
import { useReducedMotion } from "./use-reduced-motion";

export function MarbleStory({ children }: { children: ReactNode[] }) {
  const ref = useRef<HTMLElement>(null);
  const [now, setNow] = useState(0);
  const reduced = useReducedMotion();
  useEffect(() => {
    if (reduced) return;
    return onFrame(() => {
      const r = ref.current?.getBoundingClientRect();
      if (!r || r.bottom < 0) return;
      const p = clamp(-r.top / Math.max(1, r.height - innerHeight));
      setNow(p < 0.27 ? 0 : p < 0.66 ? 1 : 2);
    });
  }, [reduced]);
  return (
    <section className="lab-story" ref={ref}>
      <div className="lab-story__pin">
        <MountainScene view="story" />
        {children.map((c, i) => <div className="lab-story__say" data-now={i === now ? "true" : "false"} key={i}><div className="lab-in">{c}</div></div>)}
      </div>
    </section>
  );
}

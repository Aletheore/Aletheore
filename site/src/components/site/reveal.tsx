"use client";
import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "@/components/scenes/use-reduced-motion";
import { cn } from "@/lib/utils";

/** Fades and lifts its children in once, when they first scroll into view. Shown at once under reduced motion. */
export function Reveal({ children, className, delay = 0 }: { children: React.ReactNode; className?: string; delay?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();
  const [seen, setSeen] = useState(false);
  const shown = reduced || seen;
  useEffect(() => {
    const el = ref.current;
    if (!el || reduced) return;
    if (typeof IntersectionObserver === "undefined") { const raf = requestAnimationFrame(() => setSeen(true)); return () => cancelAnimationFrame(raf); }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setSeen(true); io.disconnect(); } }, { threshold: 0.15 });
    io.observe(el);
    return () => io.disconnect();
  }, [reduced]);
  return (
    <div ref={ref} style={{ transitionDelay: `${delay}ms` }} className={cn("transition-[opacity,transform] duration-700 ease-out", shown ? "translate-y-0 opacity-100" : "translate-y-5 opacity-0", className)}>
      {children}
    </div>
  );
}

"use client";
import { useEffect, useRef, useState } from "react";
import { Counter } from "@/components/site/counter";

/** Adds `pb-in` once the block scrolls into view, so bars grow from zero. Always visible without JS or under reduced motion. */
function useInView<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined" || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      const raf = requestAnimationFrame(() => setSeen(true));
      return () => cancelAnimationFrame(raf);
    }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setSeen(true); io.disconnect(); } }, { threshold: 0.35 });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return [ref, seen] as const;
}

const num = (s: string) => Number(s.replace(/[^0-9.]/g, ""));

/** Log-scale ladder: the same scanner on a 141-module library up to the Linux kernel. Values come from the cards below it. */
export function ScaleLadder({ rows }: { rows: { name: string; value: string }[] }) {
  const [ref, seen] = useInView<HTMLDivElement>();
  const sorted = [...rows].sort((a, b) => num(a.value) - num(b.value));
  const max = Math.log10(Math.max(...sorted.map((r) => num(r.value))));
  return (
    <div ref={ref} className={`pb ${seen ? "pb-in" : ""} mt-12 border border-line bg-raised/60 p-6`}>
      <p className="eyebrow eyebrow--section mb-2">How big is big</p>
      <h3 className="font-display text-[20px] font-bold">Same scanner. From a small library to the Linux kernel.</h3>
      <div className="mt-6 grid gap-4">
        {sorted.map((r, i) => {
          const w = Math.max(6, (Math.log10(num(r.value)) / max) * 100);
          return (
            <div key={r.name} className="grid grid-cols-[88px_1fr_auto] items-center gap-4 text-[13px]">
              <span className="font-display text-muted">{r.name}</span>
              <span className="pb-track" aria-hidden="true">
                <span className={`pb-bar ${i === sorted.length - 1 ? "pb-bar--top" : ""}`} style={{ ["--w" as string]: `${w}%`, transitionDelay: `${i * 140}ms` }} />
              </span>
              <span className="min-w-[72px] text-right font-display font-semibold tabular-nums"><Counter value={r.value} /></span>
            </div>
          );
        })}
      </div>
      <p className="mt-4 text-[11.5px] text-faint">Log scale. Modules parsed, except Linux, where it is source files parsed.</p>
    </div>
  );
}

/** air.json vs air.toon: the same evidence, half the tokens. Bar lengths are the measured percentages above. */
export function TokenBars({ saved }: { saved: number }) {
  const [ref, seen] = useInView<HTMLDivElement>();
  const toon = 100 - saved;
  return (
    <div ref={ref} className={`pb ${seen ? "pb-in" : ""} mt-6 max-w-[560px] grid gap-3`}>
      {([{ label: "air.json", w: 100, delay: 0 }, { label: "air.toon", w: toon, delay: 220 }]).map(({ label, w, delay }) => (
        <div key={label} className="grid grid-cols-[72px_1fr_52px] items-center gap-3 text-[12.5px]">
          <span className="font-display text-muted">{label}</span>
          <span className="pb-track" aria-hidden="true"><span className={`pb-bar ${label === "air.toon" ? "pb-bar--top" : "pb-bar--dim"}`} style={{ ["--w" as string]: `${w}%`, transitionDelay: `${delay}ms` }} /></span>
          <span className="text-right font-display font-semibold tabular-nums">{w === 100 ? "100%" : `${w.toFixed(1)}%`}</span>
        </div>
      ))}
      <p className="text-[11.5px] text-faint">Tokens to read the same evidence, as a share of air.json.</p>
    </div>
  );
}

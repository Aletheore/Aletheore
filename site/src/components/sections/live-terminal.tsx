"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { terminals, type TermLine } from "@/data/developers";
import { useReducedMotion } from "@/components/scenes/use-reduced-motion";

// Real CLI output from data/developers.ts, replayed: type the command, stream each step, then query the evidence.
const scan = terminals.find((t) => t.id === "scan")?.lines ?? [];
const hot = terminals.find((t) => t.id === "hotspots")?.lines ?? [];
const SCRIPT: TermLine[] = [...scan, { text: "" }, ...hot];
const STEPS = Math.max(1, scan.filter((l) => l.text.startsWith("  →")).length);

export function LiveTerminal() {
  const reduced = useReducedMotion();
  const box = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [shown, setShown] = useState<{ text: string; kind?: "cmd" | "out" }[]>([]);
  const [typing, setTyping] = useState(false);
  const [run, setRun] = useState(0);
  const [started, setStarted] = useState(false);

  useEffect(() => {
    const el = box.current;
    if (!el || typeof IntersectionObserver === "undefined") { setStarted(true); return; }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setStarted(true); io.disconnect(); } }, { threshold: 0.3 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (reduced || !started) return;
    let dead = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const wait = (ms: number) => new Promise<void>((r) => timers.push(setTimeout(r, ms)));
    (async () => {
      setShown([]);
      await wait(500);
      for (let i = 0; i < SCRIPT.length && !dead; i++) {
        const l = SCRIPT[i];
        if (l.kind === "cmd") {
          setTyping(true);
          for (let c = 1; c <= l.text.length && !dead; c++) { setShown((s) => [...s.slice(0, i), { ...l, text: l.text.slice(0, c) }]); await wait(34); }
          setTyping(false);
          await wait(380);
        } else {
          setShown((s) => [...s.slice(0, i), l]);
          await wait(l.text.startsWith("  →") ? 520 : l.text.startsWith("✓") ? 700 : 150);
        }
      }
      if (dead) return;
      await wait(6000);
      if (!dead) setRun((r) => r + 1);
    })();
    return () => { dead = true; timers.forEach(clearTimeout); };
  }, [reduced, started, run]);

  useEffect(() => { const b = body.current; if (b) b.scrollTop = b.scrollHeight; }, [shown]);

  const lines = reduced ? SCRIPT : shown;
  const scanLines = lines.slice(0, scan.length); // progress tracks the scan only, not the hotspots query that follows
  const stepsDone = scanLines.filter((l) => l.text.startsWith("  →")).length;
  const complete = scanLines.some((l) => l.text.startsWith("✓"));
  const lastArrow = (() => { for (let i = lines.length - 1; i >= 0; i--) if (lines[i].text.startsWith("  →")) return i; return -1; })();
  const pct = Math.min(100, Math.round((stepsDone / STEPS) * 100));
  const replay = useCallback(() => setRun((r) => r + 1), []);

  return (
    <div ref={box} className="lt overflow-hidden rounded-[6px] border border-line-strong bg-term shadow-[0_18px_40px_-24px_rgba(0,0,0,0.7)]">
      <div className="flex items-center gap-3 border-b border-white/10 px-4 py-2.5">
        <span className="flex gap-1.5" aria-hidden="true"><i className="lt-dot" /><i className="lt-dot" /><i className="lt-dot" /></span>
        <span className="font-display text-[11.5px] text-[#9a9384]">aletheore — scan, then ask</span>
        <span className="ml-auto flex items-center gap-3 font-display text-[11px]">
          <span className="text-muted">{complete ? "evidence ready" : `scanning ${pct}%`}</span>
          {!reduced ? <button type="button" onClick={replay} className="rounded-[3px] px-2 py-0.5 text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-stamp">replay</button> : null}
        </span>
      </div>
      <div className="lt-bar" aria-hidden="true"><span style={{ width: `${complete ? 100 : pct}%` }} /></div>
      <div ref={body} aria-hidden="true" className="h-[340px] overflow-hidden p-5 font-display text-[12.5px] leading-[1.75]">
        {lines.map((l, i) => {
          const arrow = l.text.startsWith("  →");
          const working = arrow && i === lastArrow && !complete && !reduced;
          const text = arrow ? l.text.replace("  →", "").trimStart() : l.text;
          return (
            <div key={i} className={l.kind === "cmd" ? "text-ink" : l.text.startsWith("✓") ? "font-semibold text-accent2" : "text-[#b6b09f]"}>
              {l.kind === "cmd" ? <span className="mr-2 text-stamp">$</span> : null}
              {arrow ? <span className={`lt-mark ${working ? "lt-spin" : "lt-ok"}`} /> : null}
              {text || " "}
              {i === lines.length - 1 && typing ? <span className="lt-caret" /> : null}
            </div>
          );
        })}
        {!typing && !reduced && started && !complete ? <span className="lt-caret" /> : null}
      </div>
      <pre className="sr-only">{SCRIPT.map((l) => (l.kind === "cmd" ? `$ ${l.text}` : l.text)).join("\n")}</pre>
    </div>
  );
}

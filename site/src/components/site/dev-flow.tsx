"use client";
// Developers page: three surfaces, one evidence file. The terminal changes as the visitor scrolls through the steps.
import { useEffect, useRef, useState } from "react";
import { clamp, drive, range } from "@/lib/motion";

export type FlowStep = { id: string; k: string; title: string; body: string; label: string; lines: { text: string; kind?: string }[] };

export function DevFlow({ steps }: { steps: FlowStep[] }) {
  const stage = useRef<HTMLElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const bars = useRef<(HTMLSpanElement | null)[]>([]);
  const [active, setActive] = useState(0);
  const cur = useRef(-1);

  useEffect(() => {
    if (!stage.current) return;
    const N = steps.length;
    return drive(stage.current, (p) => {
      const u = range(p, 0.04, 0.94) * N, s = clamp(Math.floor(u), 0, N - 1), f = clamp(u - s);
      if (s !== cur.current) { cur.current = s; setActive(s); }
      const lines = Array.from(body.current?.children ?? []) as HTMLElement[];
      const shown = Math.ceil(clamp(f * 1.6) * lines.length);
      lines.forEach((l, i) => { l.style.opacity = i < shown ? "1" : "0"; });
      bars.current.forEach((b, i) => { if (b) b.style.transform = `scaleX(${clamp(u - i)})`; });
    });
  }, [steps.length]);

  const cur0 = steps[active];
  return (
    <section className="stage flow" id="flow" ref={stage} style={{ height: "380svh" }} aria-label="How the three surfaces fit together">
      <div className="stage__pin flow__pin">
        <div>
          <span className="eyebrow">Three surfaces, one evidence file</span>
          <h2>Scan. Review. Ask.</h2>
          {steps.map((f, i) => (
            <div className={`flow-step${i === active ? " on" : ""}`} key={f.id}>
              <code>{f.k}</code><h3>{f.title}</h3><p>{f.body}</p>
              <span className="flow-bar"><span ref={(el) => { bars.current[i] = el; }} /></span>
            </div>
          ))}
        </div>
        <div className="term" role="img" aria-label="Terminal output for the active step">
          <div className="term__bar"><i /><i /><i /><span>{cur0.label}</span></div>
          <div className="term__body" ref={body} key={active}>
            {cur0.lines.map((l, i) => <div key={i} className={`l${l.kind === "cmd" ? " cmd" : ""}`} style={{ opacity: 0 }}>{l.text}</div>)}
          </div>
        </div>
      </div>
    </section>
  );
}

"use client";
// A sideways reel: vertical scrolling slides a row of cards while the section is pinned. The card nearest the focus line is sharp.
import { useEffect, useRef } from "react";
import { clamp, drive, range } from "@/lib/motion";

export type ReelCard = { top: [string, string]; title: string; big: string; bigLabel: string; rows: [string, string][] };

export function Reel({ id, eyebrow, title, intro, cards, length = 360 }: { id: string; eyebrow: string; title: React.ReactNode; intro: React.ReactNode; cards: ReelCard[]; length?: number }) {
  const stage = useRef<HTMLElement>(null);
  const track = useRef<HTMLOListElement>(null);
  const bar = useRef<HTMLSpanElement>(null);
  const now = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const s = stage.current, t = track.current;
    if (!s || !t) return;
    const els = Array.from(t.children) as HTMLElement[];
    return drive(s, (p) => {
      const vw = innerWidth, k = range(p, 0.04, 0.96), focus = vw < 900 ? 0.5 : 0.62;
      t.style.transform = `translate3d(${-k * Math.max(0, t.offsetLeft + t.scrollWidth - vw * 0.96)}px,0,0)`;
      const rects = els.map((c) => c.getBoundingClientRect());
      let best = Infinity, near = 0;
      rects.forEach((r, i) => {
        const off = (r.left + r.width / 2 - vw * focus) / vw, a = clamp(Math.abs(off) * 1.6);
        els[i].style.opacity = String(1 - a * 0.5);
        els[i].style.transform = `scale(${1 - a * 0.06})`;
        if (Math.abs(off) < best) { best = Math.abs(off); near = i; }
      });
      if (bar.current) bar.current.style.transform = `scaleX(${k})`;
      if (now.current) now.current.textContent = String(near + 1).padStart(2, "0");
    });
  }, []);

  return (
    <section className="stage" id={id} ref={stage} style={{ height: `${length}svh` }} aria-labelledby={`${id}-title`}>
      <div className="stage__pin proof__pin">
        <div className="reel__intro">
          <span className="eyebrow">{eyebrow}</span>
          <h2 id={`${id}-title`}>{title}</h2>
          <p>{intro}</p>
          <p className="reel__count" aria-hidden="true"><span ref={now}>01</span> / {String(cards.length).padStart(2, "0")} <span className="bar"><span ref={bar} /></span></p>
        </div>
        <ol className="reel__track" ref={track}>
          {cards.map((c) => (
            <li className="rcard" key={c.title}>
              <div className="rcard__top"><span>{c.top[0]}</span><span>{c.top[1]}</span></div>
              <h3>{c.title}</h3>
              <div className="rcard__big">{c.big}<small>{c.bigLabel}</small></div>
              <dl>{c.rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}

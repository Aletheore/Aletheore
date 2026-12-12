"use client";
// Ambient motion layer: drifting evidence graph, cursor spotlight, scroll progress, scroll-in reveals.
import { useEffect, useRef } from "react";
import { usePathname } from "next/navigation";

export function Alive() {
  const cv = useRef<HTMLCanvasElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const path = usePathname();

  // Scroll-in reveals (re-armed per route).
  useEffect(() => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    document.documentElement.dataset.alive = "1";
    const els = Array.from(document.querySelectorAll<HTMLElement>("main h2, main .bg-raised, main ol > li, main article, main section > p.eyebrow"));
    const pending = new Set<HTMLElement>();
    const show = (el: HTMLElement) => { el.setAttribute("data-rv-in", ""); pending.delete(el); io.unobserve(el); };
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) show(e.target as HTMLElement); }), { threshold: 0.12, rootMargin: "0px 0px -6% 0px" });
    // Backstop: the observer can miss elements on a fast jump or in a throttled tab. Anything now in view, or already
    // scrolled past, is revealed on the next scroll, so no content can stay hidden.
    const sweep = () => {
      const atEnd = scrollY + innerHeight >= document.documentElement.scrollHeight - 4;
      for (const el of [...pending]) if (el.getBoundingClientRect().top < (atEnd ? innerHeight : innerHeight * 0.94)) show(el);
    };
    // Scroll-driven scenes (pinned/sticky, GSAP-scrubbed) own their own motion: never touch them.
    const SCENE = "[data-active-step],[data-chain-step],[data-pr-step],[data-index],.sticky,.pin-spacer";
    const pinned = (el: HTMLElement) => !!el.closest(SCENE) || !!el.closest("section")?.querySelector(SCENE);
    els.forEach((el) => {
      if (el.closest("[role=dialog]")) return;
      if (pinned(el)) { el.closest("section")?.setAttribute("data-no-fx", ""); return; }
      const sib = el.parentElement ? Array.from(el.parentElement.children).indexOf(el) : 0;
      el.dataset.rv = "";
      el.style.transitionDelay = `${Math.min(sib, 6) * 70}ms`;
      pending.add(el);
      io.observe(el);
    });
    addEventListener("scroll", sweep, { passive: true });
    addEventListener("resize", sweep);
    const first = setTimeout(sweep, 0);
    return () => { clearTimeout(first); removeEventListener("scroll", sweep); removeEventListener("resize", sweep); io.disconnect(); };
  }, [path]);

  // Pointer spotlight + scroll progress.
  useEffect(() => {
    const move = (e: PointerEvent) => {
      const t = (e.target as HTMLElement | null)?.closest?.("main .bg-raised, main .bg-paper") as HTMLElement | null;
      if (!t) return;
      const r = t.getBoundingClientRect();
      t.style.setProperty("--mx", `${e.clientX - r.left}px`);
      t.style.setProperty("--my", `${e.clientY - r.top}px`);
    };
    const scroll = () => {
      const max = document.documentElement.scrollHeight - innerHeight;
      bar.current?.style.setProperty("--p", String(max > 0 ? scrollY / max : 0));
    };
    addEventListener("pointermove", move, { passive: true });
    addEventListener("scroll", scroll, { passive: true });
    scroll();
    return () => { removeEventListener("pointermove", move); removeEventListener("scroll", scroll); };
  }, []);

  // Drifting evidence graph with travelling packets.
  useEffect(() => {
    const c = cv.current, ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0, h = 0, raf = 0;
    const mouse = { x: -999, y: -999 };
    type N = { x: number; y: number; vx: number; vy: number; r: number };
    let nodes: N[] = [];
    const pulses: { a: number; b: number; t: number }[] = [];
    const resize = () => {
      const dpr = Math.min(devicePixelRatio || 1, 2);
      w = innerWidth; h = innerHeight; c.width = w * dpr; c.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      nodes = Array.from({ length: Math.round(Math.min(80, (w * h) / 18000)) }, () => ({ x: Math.random() * w, y: Math.random() * h, vx: (Math.random() - 0.5) * 0.35, vy: (Math.random() - 0.5) * 0.35, r: 1 + Math.random() * 1.8 }));
    };
    const draw = () => {
      const cs = getComputedStyle(document.documentElement);
      const a1 = cs.getPropertyValue("--c-accent").trim(), a2 = cs.getPropertyValue("--c-accent2").trim();
      ctx.clearRect(0, 0, w, h);
      for (const n of nodes) {
        if (!reduce) {
          n.x += n.vx; n.y += n.vy;
          const dx = n.x - mouse.x, dy = n.y - mouse.y;
          if (dx * dx + dy * dy < 22000) { n.x += dx * 0.0016; n.y += dy * 0.0016; }
          if (n.x < -20) n.x = w + 20; if (n.x > w + 20) n.x = -20;
          if (n.y < -20) n.y = h + 20; if (n.y > h + 20) n.y = -20;
        }
      }
      ctx.lineWidth = 1;
      for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
        const d = Math.hypot(nodes[i].x - nodes[j].x, nodes[i].y - nodes[j].y);
        if (d < 150) {
          ctx.globalAlpha = (1 - d / 150) * 0.28; ctx.strokeStyle = a1; ctx.beginPath(); ctx.moveTo(nodes[i].x, nodes[i].y); ctx.lineTo(nodes[j].x, nodes[j].y); ctx.stroke();
          if (!reduce && pulses.length < 14 && Math.random() < 0.0009) pulses.push({ a: i, b: j, t: 0 });
        }
      }
      for (const n of nodes) { ctx.globalAlpha = 0.6; ctx.fillStyle = n.r > 2.2 ? a2 : a1; ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, 7); ctx.fill(); }
      for (let k = pulses.length - 1; k >= 0; k--) {
        const p = pulses[k]; p.t += 0.018; const A = nodes[p.a], B = nodes[p.b];
        if (p.t >= 1 || !A || !B || Math.hypot(A.x - B.x, A.y - B.y) > 170) { pulses.splice(k, 1); continue; }
        ctx.globalAlpha = 0.95; ctx.fillStyle = a2; ctx.shadowColor = a2; ctx.shadowBlur = 14; ctx.beginPath(); ctx.arc(A.x + (B.x - A.x) * p.t, A.y + (B.y - A.y) * p.t, 3, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
      }
      ctx.globalAlpha = 1;
      if (!reduce) raf = requestAnimationFrame(draw);
    };
    const mv = (e: PointerEvent) => { mouse.x = e.clientX; mouse.y = e.clientY; };
    resize(); draw();
    const onResize = () => { resize(); if (reduce) draw(); };
    addEventListener("resize", onResize); addEventListener("pointermove", mv, { passive: true });
    return () => { cancelAnimationFrame(raf); removeEventListener("resize", onResize); removeEventListener("pointermove", mv); };
  }, []);

  return (
    <>
      <div ref={bar} className="al-progress" aria-hidden />
      <canvas ref={cv} aria-hidden style={{ position: "fixed", inset: 0, zIndex: -1, pointerEvents: "none" }} />
    </>
  );
}

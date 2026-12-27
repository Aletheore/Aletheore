"use client";
// Every expert in the model as one mark. The removed ones fall away when the map comes into view.
import { useEffect, useRef } from "react";
import { BLOCKS, EXPERTS, isKept } from "@/data/penteli-experts";
import { clamp } from "@/lib/motion";

export function ExpertMap({ label }: { label: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current, ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    let t = matchMedia("(prefers-reduced-motion: reduce)").matches ? 1 : 0, raf = 0;
    const draw = () => {
      const w = canvas.clientWidth;
      if (!w) return;
      const folded = w < 700; // narrow screens fold each row of 256 into four rows of 64
      const cols = folded ? EXPERTS / 4 : EXPERTS, rows = folded ? BLOCKS * 4 : BLOCKS;
      const r = Math.min(devicePixelRatio || 1, 2), h = w * (folded ? 0.95 : 0.3);
      if (canvas.width !== Math.round(w * r)) { canvas.style.height = `${h}px`; canvas.width = Math.round(w * r); canvas.height = Math.round(h * r); }
      const cw = canvas.width / cols, ch = canvas.height / rows;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      for (let b = 0; b < BLOCKS; b++) for (let e = 0; e < EXPERTS; e++) {
        const kept = isKept(b, e);
        const fall = kept ? 0 : clamp(t * 1.7 - (((e * 73 + b * 151) % 256) / 256) * 0.7);
        if (fall >= 1) continue;
        ctx.globalAlpha = kept ? 0.55 + 0.45 * clamp(t * 1.5) : (1 - fall) * 0.55;
        ctx.fillStyle = kept ? "#E6F3F1" : "#E58A62";
        ctx.fillRect((folded ? e % 64 : e) * cw, (folded ? b * 4 + (e >> 6) : b) * ch + fall * fall * 70 * r, cw * 0.68, ch * 0.7);
      }
    };
    const ro = new ResizeObserver(draw);
    ro.observe(canvas.parentElement!);
    const io = new IntersectionObserver((es) => {
      if (!es.some((e) => e.isIntersecting)) return;
      io.disconnect();
      const t0 = performance.now() + 500;
      const step = (now: number) => { t = Math.max(t, clamp((now - t0) / 2600)); draw(); if (t < 1) raf = requestAnimationFrame(step); };
      raf = requestAnimationFrame(step);
    }, { threshold: 0.35 });
    io.observe(canvas);
    return () => { ro.disconnect(); io.disconnect(); cancelAnimationFrame(raf); };
  }, []);
  return <canvas className="lab-map" ref={ref} role="img" aria-label={label} />;
}

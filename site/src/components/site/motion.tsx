"use client";
// Page-wide behaviour that works on plain server-rendered markup: scroll reveals, counters, copy buttons, the scroll progress bar,
// the contents list that follows the reader, and the edge-to-edge wordmark. Re-armed on every route change.
import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { clamp, easeOutCubic, onFrame } from "@/lib/motion";

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const fmt = (n: number, d: number) => n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

function countUp(el: HTMLElement) {
  const raw = el.dataset.count ?? "";
  const to = parseFloat(raw.replace(/,/g, ""));
  const d = (raw.split(".")[1] ?? "").length;
  const suf = el.dataset.suffix ?? "";
  if (reduced() || Number.isNaN(to)) return;
  const t0 = performance.now();
  const step = (t: number) => {
    const k = easeOutCubic(clamp((t - t0) / 1400));
    el.textContent = fmt(to * k, d) + suf;
    if (k < 1) requestAnimationFrame(step);
  };
  el.textContent = fmt(0, d) + suf;
  requestAnimationFrame(step);
}

export function Motion() {
  const path = usePathname();
  useEffect(() => {
    const $$ = <T extends HTMLElement>(s: string) => Array.from(document.querySelectorAll<T>(s));
    const stops: (() => void)[] = [];

    // Reveals (and bars / counters inside them). Content stays visible without script: .js is added here, not in the markup.
    document.documentElement.classList.add("js");
    const io = new IntersectionObserver((es) => es.forEach((e) => {
      if (!e.isIntersecting) return;
      const t = e.target as HTMLElement;
      t.classList.add("is-in");
      t.querySelectorAll<HTMLElement>("[data-count]").forEach(countUp);
      if (t.dataset.count) countUp(t);
      io.unobserve(t);
    }), { rootMargin: "0px 0px -8% 0px" });
    $$("[data-reveal]").forEach((el) => io.observe(el));
    const backstop = setTimeout(() => $$("[data-reveal]").forEach((el) => el.classList.add("is-in")), 5000);
    stops.push(() => { io.disconnect(); clearTimeout(backstop); });

    // Copy buttons.
    const onClick = (e: MouseEvent) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>(".copy button");
      if (!b) return;
      if (!navigator.clipboard) return;
      const o = b.textContent;
      navigator.clipboard.writeText(b.dataset.copy ?? "").then(() => {
        b.textContent = "Copied";
        setTimeout(() => { b.textContent = o; }, 1400);
      }, () => {});
    };
    document.addEventListener("click", onClick);
    stops.push(() => document.removeEventListener("click", onClick));

    // Scroll progress bar and the contents list.
    const prog = document.querySelector<HTMLElement>(".progress");
    const links = $$<HTMLAnchorElement>(".toc a");
    const targets = links.map((a) => document.getElementById(decodeURIComponent((a.getAttribute("href") ?? "").slice(1)))).filter(Boolean) as Element[];
    stops.push(onFrame(() => {
      if (prog) prog.style.transform = `scaleX(${clamp(scrollY / Math.max(1, document.documentElement.scrollHeight - innerHeight))})`;
      if (targets.length) {
        let cur = 0;
        targets.forEach((t, i) => { if (t.getBoundingClientRect().top < innerHeight * 0.35) cur = i; });
        links.forEach((a, i) => a.classList.toggle("on", i === cur));
      }
    }));

    // Wordmark that spans its container exactly (measured at a probe size, not guessed in vw).
    const wm = document.querySelector<HTMLElement>(".wordmark");
    if (wm?.parentElement) {
      const par = wm.parentElement;
      const fit = () => {
        wm.style.fontSize = "100px";
        const cs = getComputedStyle(par);
        const av = par.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
        if (wm.offsetWidth > 0) wm.style.fontSize = `${(100 * av) / wm.offsetWidth}px`;
      };
      fit();
      void document.fonts?.ready.then(fit);
      const ro = new ResizeObserver(fit);
      ro.observe(par);
      stops.push(() => ro.disconnect());
    }
    return () => stops.forEach((s) => s());
  }, [path]);
  return null;
}

"use client";
// The painted mountain behind a section. The still picture in CSS shows until the live one is ready, and stays when motion is
// reduced or the browser has no hardware WebGL.
import { useEffect, useRef } from "react";
import { clamp, easeOutCubic } from "@/lib/motion";
import type { Scene } from "@/lib/painted-mountain";
import { useReducedMotion } from "./use-reduced-motion";

export type MountainView = "rise" | "dawn" | "story" | "route";
const CAMPS = ["file", "line", "symbol", "owner", "commit", "risk"] as const;
const PEAK: Record<MountainView, number> = { rise: 3.5, dawn: -2.2, story: 3.1, route: 2.9 };

export function MountainScene({ view }: { view: MountainView }) {
  const host = useRef<HTMLDivElement>(null);
  const route = useRef<SVGSVGElement>(null);

  const reduced = useReducedMotion();

  useEffect(() => {
    const el = host.current;
    if (!el || reduced) return;
    delete el.dataset.still;
    let scene: Scene | null = null, gone = false;
    let pointer = 0, sway = 0;
    const onMove = (e: PointerEvent) => { pointer = e.clientX / innerWidth - 0.5; };
    addEventListener("pointermove", onMove, { passive: true });

    void import("@/lib/painted-mountain").then(({ startScene, smooth, routeToSummit }) => {
      if (gone) return;
      const section = el.closest("section")!;
      const narrow = () => innerWidth < 700;
      let started = 0, progress = 0, reached: number | null = null;
      let path: [number, number][] = [], pathKey = "";

      const tick = ({ state }: Scene, now: number) => {
        started ||= now;
        state.peak = narrow() ? 0.25 : PEAK[view];
        sway += (pointer - sway) * 0.03;
        state.pan = sway * 0.5;
        if (view === "rise") {
          const k = clamp((now - started) / 5.5);
          state.up = 0.12 + 0.88 * easeOutCubic(k);
          state.dawn = smooth(0.1, 0.95, k);
          state.pitch = (narrow() ? 0.25 : 0.19) + 0.1 * clamp(scrollY / innerHeight);
        } else if (view === "story") {
          const r = section.getBoundingClientRect();
          progress += (clamp(-r.top / Math.max(1, r.height - innerHeight)) - progress) * 0.09;
          state.cut = smooth(0.14, 0.72, progress);
          state.dawn = smooth(0.36, 0.92, progress);
          state.pitch = 0.18 + 0.03 * progress;
        } else if (view === "route") state.pitch = narrow() ? 0.43 : 0.2;
      };

      const drawRoute = ({ state, project }: Scene, now: number) => {
        const svg = route.current;
        if (!svg) return;
        const r = el.getBoundingClientRect();
        if (reached === null && r.top < innerHeight * 0.55) reached = now;
        const k = reached === null ? 0 : clamp((now - reached) / 4.5);
        const key = `${state.peak}/${state.pitch}/${(r.width / r.height).toFixed(2)}`;
        if (key !== pathKey) { pathKey = key; path = routeToSummit(state, r.width / r.height); }
        const spot = (i: number) => { const [x, y] = project(...path[i]); return [x * r.width, y * r.height]; };
        const last = Math.round(k * (path.length - 1));
        svg.querySelector("polyline")!.setAttribute("points", path.slice(0, last + 1).map((_, i) => spot(i).map((v) => v.toFixed(1)).join()).join(" "));
        svg.querySelectorAll<SVGGElement>("g").forEach((g, i) => {
          const u = i / (CAMPS.length - 1);
          const [x, y] = spot(Math.round(u * (path.length - 1)));
          g.setAttribute("transform", `translate(${x.toFixed(1)} ${y.toFixed(1)})`);
          g.style.opacity = k > 0 && k >= u - 0.001 ? "1" : "0";
        });
      };

      scene = startScene(el, view === "rise" ? { up: 0.12, dawn: 0 } : view === "story" ? { cut: 0, dawn: 0 } : view === "route" ? { day: 1, dawn: 0, pitch: 0.2 } : { pitch: 0.13 }, tick, view === "route" ? drawRoute : undefined);
      if (!scene) el.dataset.still = "true";
    }).catch(() => { if (!gone) el.dataset.still = "true"; });
    return () => { gone = true; removeEventListener("pointermove", onMove); scene?.stop(); };
  }, [view, reduced]);

  return (
    <div className={`lab-art lab-art--${view}`} aria-hidden="true">
      <div className="lab-art__canvas" ref={host} />
      {view === "route" ? (
        <svg className="lab-route" ref={route}>
          <polyline fill="none" stroke="#A33327" strokeWidth="4" strokeLinejoin="round" strokeLinecap="round" />
          {CAMPS.map((c) => <g key={c} opacity="0"><circle r="8" fill="#F7F5F2" stroke="#A33327" strokeWidth="4" /><text x="17" y="5">{c}</text></g>)}
        </svg>
      ) : null}
    </div>
  );
}

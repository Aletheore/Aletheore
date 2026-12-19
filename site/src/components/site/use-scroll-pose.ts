"use client";
import { useEffect, useState } from "react";
import type { MascotMotion, MascotPose } from "@/lib/aletheore-mascot";

export type ScrollPose = { pose: MascotPose; motion: MascotMotion; lean: number; label: string | null };
const REST: ScrollPose = { pose: "neutral", motion: "none", lean: 0, label: null };

/**
 * Theo reacts to the page: walks while you scroll (leaning the way you go), hops when you reach the end,
 * dozes off after a while, and hops awake on the next movement. Does nothing under reduced motion.
 */
export function useScrollPose(active: boolean): ScrollPose {
  const [s, setS] = useState<ScrollPose>(REST);

  useEffect(() => {
    if (!active || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let last = scrollY, lean = 0, step = 0, resting = false, atEnd = false;
    let stride: ReturnType<typeof setInterval> | null = null;
    let stopT: ReturnType<typeof setTimeout> | null = null;
    let idleT: ReturnType<typeof setTimeout> | null = null;
    let hopT: ReturnType<typeof setTimeout> | null = null;
    const set = (next: ScrollPose) => setS(next);

    const armIdle = () => {
      if (idleT) clearTimeout(idleT);
      idleT = setTimeout(() => { resting = true; set({ pose: "resting", motion: "none", lean: 0, label: "zzz… ask me anything" }); }, 22000);
    };
    const hop = (then: ScrollPose) => {
      set({ pose: "jump-ready", motion: "jump", lean: 0, label: then.label });
      if (hopT) clearTimeout(hopT);
      hopT = setTimeout(() => set(then), 950);
    };
    const settle = () => {
      if (stride) { clearInterval(stride); stride = null; }
      set(atEnd ? { pose: "success", motion: "none", lean: 0, label: "End of the trail." } : REST);
    };
    const onScroll = () => {
      const y = scrollY, dy = y - last; last = y;
      if (!dy) return;
      if (resting) { resting = false; hop(REST); armIdle(); return; }
      armIdle();
      const reachedEnd = document.documentElement.scrollHeight - innerHeight - y < 40;
      if (reachedEnd && !atEnd) { atEnd = true; if (stride) { clearInterval(stride); stride = null; } hop({ pose: "success", motion: "none", lean: 0, label: "End of the trail." }); return; }
      if (!reachedEnd) atEnd = false;
      lean = dy > 0 ? 5 : -5;
      if (!stride) {
        stride = setInterval(() => { step ^= 1; set({ pose: step ? "walking" : "neutral", motion: "none", lean, label: "Following the evidence…" }); }, 210);
        set({ pose: "walking", motion: "none", lean, label: "Following the evidence…" });
      }
      if (stopT) clearTimeout(stopT);
      stopT = setTimeout(settle, 480);
    };
    const wake = () => {
      if (!resting) { armIdle(); return; }
      resting = false; hop(REST); armIdle();
    };
    armIdle();
    addEventListener("scroll", onScroll, { passive: true });
    addEventListener("pointermove", wake, { passive: true });
    addEventListener("keydown", wake);
    return () => {
      removeEventListener("scroll", onScroll); removeEventListener("pointermove", wake); removeEventListener("keydown", wake);
      [stopT, idleT, hopT].forEach((t) => t && clearTimeout(t)); if (stride) clearInterval(stride);
      setS(REST);
    };
  }, [active]);

  return s;
}

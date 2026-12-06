"use client";
import { Check, GitPullRequest, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { candidates, diffLines, evidenceChecks, prSteps } from "@/data/pr-review-flow";
import { stepForProgress } from "@/lib/scroll-steps";
import { cn } from "@/lib/utils";
import { useReducedMotion } from "./use-reduced-motion";

function Card({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("overflow-hidden rounded-[6px] border border-line-strong bg-term shadow-[0_18px_40px_-24px_rgba(0,0,0,0.7)]", className)}>{children}</div>;
}

function Diff({ scan }: { scan?: boolean }) {
  return (
    <div className="relative font-display text-[12.5px] leading-[1.9]">
      {diffLines.map((l, i) => (
        <div key={i} className={cn("relative flex gap-3 px-4", l.kind === "add" && "bg-success/10", l.kind === "del" && "bg-error/10")}>
          <span className="w-6 shrink-0 text-right text-faint">{l.n}</span>
          <span className={cn("w-3 shrink-0", l.kind === "add" ? "text-success" : l.kind === "del" ? "text-error" : "text-faint")}>{l.kind === "add" ? "+" : l.kind === "del" ? "−" : " "}</span>
          <span className="whitespace-pre text-ink">{l.text}</span>
        </div>
      ))}
      {scan ? <div className="pr-scanline pointer-events-none absolute inset-x-0 h-8 bg-gradient-to-b from-transparent via-white/10 to-transparent" aria-hidden="true" /> : null}
    </div>
  );
}

function Stage({ step }: { step: number }) {
  const id = prSteps[Math.min(Math.max(step, 0), prSteps.length - 1)].id;
  return (
    <Card key={id} className="pr-stage">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5 font-display text-[11.5px] text-muted">
        <GitPullRequest className="size-3.5" aria-hidden="true" /> billing/credits.py <span className="text-faint">· example pull request</span>
      </div>
      {id === "push" ? (
        <div className="space-y-3 p-5 font-display text-[12.5px]">
          <div className="flex items-center gap-3"><span className="size-2 rounded-full bg-needs" /> <span>push · 3 commits · 2 files changed</span></div>
          <div className="flex items-center gap-3 text-muted"><span className="pr-pulse size-2 rounded-full bg-stamp" /> aletheore · review queued</div>
          <div className="mt-2 border-t border-dashed border-line-strong pt-3 text-faint">skipped automatically: bot PRs · drafts · [skip review]</div>
        </div>
      ) : null}
      {id === "scan" ? (
        <ul className="space-y-2.5 p-5 font-display text-[12.5px]">
          {evidenceChecks.map((c, i) => (
            <li key={c} className="pr-row flex items-center gap-3" style={{ animationDelay: `${i * 160}ms` }}>
              <Check className="size-3.5 text-success" aria-hidden="true" /> {c}
            </li>
          ))}
        </ul>
      ) : null}
      {id === "review" ? <div className="py-3"><Diff scan /></div> : null}
      {id === "verify" ? (
        <ul className="space-y-2 p-5 font-display text-[12.5px]">
          {candidates.map((c, i) => (
            <li key={c.text} className="pr-row flex items-start gap-3" style={{ animationDelay: `${i * 140}ms` }}>
              {c.keep ? <Check className="mt-0.5 size-3.5 shrink-0 text-success" aria-hidden="true" /> : <X className="mt-0.5 size-3.5 shrink-0 text-error" aria-hidden="true" />}
              <span className={c.keep ? "text-ink" : "text-faint line-through"}>{c.text}</span>
            </li>
          ))}
          <li className="border-t border-dashed border-line-strong pt-3 text-faint">{candidates.length} candidates · {candidates.filter((c) => c.keep).length} posted</li>
        </ul>
      ) : null}
      {id === "comment" ? (
        <div>
          <div className="py-3"><Diff /></div>
          <div className="pr-row mx-4 mb-4 rounded-[4px] border border-line-strong bg-raised p-4 text-[13px] leading-[1.6]">
            <p className="mb-1 font-display text-[11px] text-faint">aletheore · line 39</p>
            <p>Refunds credit <code className="font-display text-[12px]">order.total - order.fee</code>, but <code className="font-display text-[12px]">charge()</code> in <code className="font-display text-[12px]">billing/credits.py:42</code> reserved the full total, so each refund leaves the user short by the fee.</p>
            <p className="mt-3 font-display text-[11px] text-faint">Suggested change · Reply /dismiss to drop this finding</p>
          </div>
        </div>
      ) : null}
    </Card>
  );
}

export function PrReviewScene() {
  const root = useRef<HTMLElement>(null);
  const [scrollStep, setStep] = useState(0);
  const [mobile, setMobile] = useState<boolean | null>(null);
  const reduced = useReducedMotion();
  const steps = prSteps;
  const active = reduced && mobile !== true ? steps.length - 1 : scrollStep;

  useEffect(() => {
    const q = window.matchMedia("(max-width: 767px)");
    const update = () => setMobile(q.matches);
    update();
    q.addEventListener("change", update);
    return () => q.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    const el = root.current;
    if (!el || mobile === null) return;
    if (mobile) {
      const cards = Array.from(el.querySelectorAll<HTMLElement>("[data-pr-step]"));
      let frame = 0;
      const update = () => {
        frame = 0;
        const target = window.innerHeight * 0.72;
        setStep(cards.reduce((best, c, i) => (Math.abs(c.getBoundingClientRect().top - target) < Math.abs(cards[best].getBoundingClientRect().top - target) ? i : best), 0));
      };
      const onScroll = () => { if (!frame) frame = requestAnimationFrame(update); };
      update();
      window.addEventListener("scroll", onScroll, { passive: true });
      return () => { window.removeEventListener("scroll", onScroll); cancelAnimationFrame(frame); };
    }
    if (reduced) return;
    let cancelled = false;
    let revert: (() => void) | null = null;
    (async () => {
      const { gsap } = await import("gsap");
      const { ScrollTrigger } = await import("gsap/ScrollTrigger");
      if (cancelled) return;
      gsap.registerPlugin(ScrollTrigger);
      const mm = gsap.matchMedia();
      mm.add("(min-width: 768px)", () => {
        const t = ScrollTrigger.create({
          trigger: el, start: "top top", end: () => `+=${steps.length * 55}%`, pin: true, anticipatePin: 1,
          onUpdate: (self) => setStep((p) => { const n = stepForProgress(self.progress, steps.length); return n === p ? p : n; }),
        });
        return () => t.kill();
      });
      revert = () => mm.revert();
    })();
    return () => { cancelled = true; revert?.(); };
  }, [reduced, mobile, steps.length]);

  return (
    <div>
      <section ref={root} aria-labelledby="pr-run-title" className="relative mx-auto w-full max-w-[1080px] px-8 py-16 md:flex md:min-h-screen md:items-center md:py-0">
        <div className="grid w-full grid-cols-1 gap-x-10 md:grid-cols-2 md:items-center">
          <div className="md:col-start-1 md:row-start-1">
            <p className="eyebrow eyebrow--section mb-3">How a review runs</p>
            <h2 id="pr-run-title" className="font-display text-[clamp(26px,3.6vw,38px)] font-bold leading-[1.1] tracking-[-0.015em]">From push to comment, in five steps.</h2>
            <p className="mt-4 max-w-[48ch] text-[15px] leading-[1.65] text-muted">Scroll to follow one review. The pull request shown is an illustrative example, not a real customer repository.</p>
          </div>
          <div className="sticky top-[76px] z-10 my-6 md:relative md:top-auto md:col-start-2 md:row-span-2 md:row-start-1 md:my-0">
            <Stage step={active} />
          </div>
          <ol className="flex flex-col gap-2 md:col-start-1 md:row-start-2 md:mt-8">
            {steps.map((s, i) => (
              <li key={s.id} data-pr-step aria-current={i === active ? "step" : undefined}
                className={cn("rounded-[4px] border px-4 py-3 transition-colors duration-300", i === active ? "border-stamp bg-stamp-soft" : "border-line bg-raised")}>
                <span className="font-display text-[11px] text-faint">{s.label}</span>
                <p className={cn("font-display text-[13.5px] font-semibold", i === active && "text-stamp")}>{s.title}</p>
                <p className={cn("text-[12.5px] leading-[1.55] text-muted", i !== active && "md:hidden")}>{s.detail}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>
    </div>
  );
}

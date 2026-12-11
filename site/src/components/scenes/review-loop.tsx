"use client";
import { useEffect, useState } from "react";
import { useReducedMotion } from "./use-reduced-motion";

// The real finding already shown further down this page (grafana/grafana#90045), played as a loop:
// a push lands, the scan sweeps the diff, the comment appears on the line, then it resets.
const LINES = [
  { t: "go func() {", add: false },
  { t: "    startLegacy := time.Now()", add: false },
  { t: "    _, err := d.Legacy.DeleteCollection(ctx, …)", add: false },
  { t: "    d.recordStorageDuration(err != nil, …, startLegacy)", add: true },
  { t: "}()", add: false },
];
const SCAN_STEP = 520;

export function ReviewLoop() {
  const reduced = useReducedMotion();
  const [phase, setPhase] = useState(0); // 0 push, 1-5 scanning line n-1, 6 comment, 7 hold
  useEffect(() => {
    if (reduced) return;
    const ms = phase === 0 ? 900 : phase <= LINES.length ? SCAN_STEP : phase === LINES.length + 1 ? 1200 : 4200;
    const t = setTimeout(() => setPhase((p) => (p >= LINES.length + 2 ? 0 : p + 1)), ms);
    return () => clearTimeout(t);
  }, [phase, reduced]);
  const scanIdx = reduced ? -1 : phase >= 1 && phase <= LINES.length ? phase - 1 : -1;
  const flagged = reduced || phase >= LINES.length + 1;
  const pushed = reduced || phase >= 0;

  return (
    <div className="rl overflow-hidden rounded-[6px] border border-line-strong bg-term shadow-[0_18px_40px_-24px_rgba(0,0,0,0.7)]" aria-label="A real finding: recordStorageDuration called instead of recordLegacyDuration in DeleteCollection">
      <div className="flex items-center justify-between border-b border-line px-4 py-2.5 font-display text-[11.5px] text-muted">
        <span>dualwriter_mode3.go · DeleteCollection</span>
        <span className={`rl-push ${pushed ? "rl-push--on" : ""}`} key={phase === 0 ? "p0" : "p"}>{phase === 0 && !reduced ? "new push…" : flagged ? "1 finding" : "scanning"}</span>
      </div>
      <div className="relative py-3 font-display text-[12.5px] leading-[1.9]">
        {LINES.map((l, i) => (
          <div key={i} className={`rl-line flex gap-3 px-4 ${l.add ? "bg-success/10" : ""} ${scanIdx === i ? "rl-line--scan" : ""} ${flagged && l.add ? "rl-line--flag" : ""}`}>
            <span className={`w-3 shrink-0 ${l.add ? "text-success" : "text-faint"}`}>{l.add ? "+" : " "}</span>
            <span className="whitespace-pre">{l.t}</span>
          </div>
        ))}
      </div>
      <div className={`rl-comment mx-4 mb-4 rounded-[4px] border border-line-strong bg-raised p-4 text-[13px] leading-[1.6] ${flagged ? "rl-comment--on" : ""}`}>
        <p className="mb-1 flex items-center justify-between font-display text-[11px] text-faint"><span>aletheore · DeleteCollection</span><span className="rl-sev">needs a person</span></p>
        <p className="font-semibold">recordStorageDuration called instead of recordLegacyDuration</p>
        <p className="mt-1 text-muted">Legacy durations and errors get attributed to Storage metrics. Reply <code className="font-display text-[12px]">/dismiss</code> to drop it.</p>
      </div>
    </div>
  );
}

"use client";
import { useEffect, useState } from "react";
import { evidenceChain } from "@/data/evidence-chain";
import { useReducedMotion } from "./use-reduced-motion";

// A hub with the evidence chain around it: a lit line travels out to one node at a time. Values are real,
// read from a historical scan of Aletheore's own repository.
const W = 480, H = 400, HUB = { x: 240, y: 196 };
const SLOTS = [
  { x: 240, y: 44, side: "mid" }, { x: 356, y: 116, side: "right" }, { x: 356, y: 280, side: "right" },
  { x: 240, y: 352, side: "mid" }, { x: 124, y: 280, side: "left" }, { x: 124, y: 116, side: "left" },
] as const;

function Tile({ x, y, s = 1, className = "" }: { x: number; y: number; s?: number; className?: string }) {
  const w = 28 * s, h = 15 * s, d = 11 * s;
  return (
    <g className={className}>
      <polygon className="hub-left" points={`${x - w},${y} ${x},${y + h} ${x},${y + h + d} ${x - w},${y + d}`} />
      <polygon className="hub-right" points={`${x + w},${y} ${x},${y + h} ${x},${y + h + d} ${x + w},${y + d}`} />
      <polygon className="hub-top" points={`${x},${y - h} ${x + w},${y} ${x},${y + h} ${x - w},${y}`} />
    </g>
  );
}

export function EvidenceHub() {
  const steps = evidenceChain.steps.slice(0, SLOTS.length);
  const reduced = useReducedMotion();
  const [i, setI] = useState(0);
  useEffect(() => {
    if (reduced) return;
    const t = setInterval(() => setI((v) => (v + 1) % steps.length), 2600);
    return () => clearInterval(t);
  }, [reduced, steps.length]);
  const cur = steps[i];
  const slot = SLOTS[i];
  const path = `M${HUB.x},${HUB.y} L${slot.x},${slot.y}`;

  return (
    <figure className="hub m-0" aria-label="The evidence chain: endpoint, handler, symbol, owner, last touched, verdict, all resolved from one scan">
      <svg viewBox={`0 0 ${W} ${H}`} className="hub-svg" aria-hidden="true">
        <defs>
          <radialGradient id="hubGlow" cx="50%" cy="50%" r="50%">
            <stop offset="0" stopColor="var(--c-accent)" stopOpacity=".35" /><stop offset="1" stopColor="var(--c-accent)" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle cx={HUB.x} cy={HUB.y} r="150" fill="url(#hubGlow)" />
        <circle className="hub-ring" cx={HUB.x} cy={HUB.y} r="40" />
        <circle className="hub-ring hub-ring--b" cx={HUB.x} cy={HUB.y} r="40" />
        {SLOTS.map((s, k) => (
          <line key={k} className="hub-line" x1={HUB.x} y1={HUB.y} x2={s.x} y2={s.y} />
        ))}
        <path key={`flow-${i}`} className="hub-flow" d={path} />
        {!reduced ? (
          <circle key={`dot-${i}`} className="hub-dot" r="4.5">
            <animateMotion dur="1.1s" repeatCount="indefinite" path={path} />
          </circle>
        ) : null}
        {SLOTS.map((s, k) => (
          <g key={k} className={`hub-node ${k === i ? "hub-node--on" : ""}`}>
            <Tile x={s.x} y={s.y} />
            <text
              className="hub-label"
              x={s.side === "right" ? s.x + 38 : s.side === "left" ? s.x - 38 : s.x}
              y={s.side === "mid" ? (k === 0 ? s.y - 26 : s.y + 46) : s.y + 5}
              textAnchor={s.side === "right" ? "start" : s.side === "left" ? "end" : "middle"}
            >{steps[k].label === "last touched" ? "touched" : steps[k].label}</text>
          </g>
        ))}
        <Tile x={HUB.x} y={HUB.y - 8} s={2.1} className="hub-core" />
        <image href="/assets/logo-mark.png" x={HUB.x - 17} y={HUB.y - 38} width="34" height="34" />
      </svg>
      <figcaption className="hub-read" aria-live="off">
        <span key={cur.id} className="hub-read-in">
          <span className="hub-read-k">{cur.label}</span>
          <span className="hub-read-v font-display">{cur.value}</span>
        </span>
        <span className="hub-read-note">From a historical scan of Aletheore&apos;s repository.</span>
      </figcaption>
    </figure>
  );
}

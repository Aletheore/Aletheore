"use client";
// The home page's scroll moment: one finding resolves down the evidence chain as the visitor scrolls. Illustrative data.
import Link from "next/link";
import { useEffect, useRef } from "react";
import { installGitHubAppHref } from "@/data/site-links";
import { clamp, drive, easeOutCubic, range } from "@/lib/motion";

const NODES = [
  ["file", "src/billing/webhook.py", "Where the finding lives"],
  ["line", "L142", "Inside the changed hunk of this PR"],
  ["symbol", "verify_signature()", "Called from 3 endpoints"],
  ["owner", "billing-team", "71% of the lines in this file"],
  ["commit", "a91c3f0 · 9 days ago", "Introduced the literal secret"],
  ["dependency", "stripe-python 7.4.0", "Reads the secret at runtime"],
  ["risk", "High", "Secret reachable from a public route"],
] as const;
const Y0 = 24, Y1 = 446, STEP = (Y1 - Y0) / (NODES.length - 1);

export function HeroChain() {
  const stage = useRef<HTMLElement>(null);
  const spine = useRef<SVGPathElement>(null);
  const rider = useRef<SVGGElement>(null);
  const rows = useRef<(SVGGElement | null)[]>([]);
  const resolved = useRef<HTMLElement>(null);
  const state = useRef<HTMLSpanElement>(null);
  const verdict = useRef<HTMLDivElement>(null);
  const hint = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!stage.current) return;
    let cur = -1;
    // 0.00-0.08 hold the page · 0.08-0.86 the line draws, one node per seventh · 0.84-0.94 the verdict stamps
    return drive(stage.current, (p) => {
      const k = range(p, 0.08, 0.86);
      spine.current?.style.setProperty("stroke-dashoffset", String(1 - k));
      rider.current?.setAttribute("transform", `translate(26 ${Y0 + k * (Y1 - Y0)})`);
      let n = 0;
      rows.current.forEach((g, i) => {
        if (!g) return;
        const on = k >= i / 6 - 0.001 && p > 0.08;
        if (on) n++;
        g.querySelector<SVGElement>(".core")!.style.opacity = on ? "1" : "0";
        g.querySelector<SVGElement>(".ring")!.style.stroke = on ? "#A33327" : "#C4BEAC";
        g.querySelector<SVGElement>(".txt")!.style.opacity = on ? "1" : "0.28";
        g.querySelector<SVGElement>(".node-note")!.style.opacity = on ? "1" : "0";
      });
      if (n !== cur) {
        cur = n;
        if (resolved.current) resolved.current.textContent = String(n);
        if (state.current) state.current.textContent = n === 7 ? "Resolved" : n ? "Resolving" : "Scanning";
      }
      const v = easeOutCubic(range(p, 0.84, 0.94));
      if (verdict.current) { verdict.current.style.opacity = String(v); verdict.current.style.transform = `rotate(-6deg) scale(${1.4 - 0.4 * v})`; }
      if (hint.current) hint.current.style.transform = `scaleX(${clamp(range(p, 0, 0.9))})`;
    });
  }, []);

  return (
    <section className="stage hero" id="hero" ref={stage} style={{ height: "420svh" }} aria-labelledby="hero-title">
      <div className="stage__pin hero__pin">
        <div className="hero__copy">
          <span className="eyebrow">Repository evidence</span>
          <h1 id="hero-title">Most AI tools summarize.<br />Aletheore <span className="serif">resolves</span>.</h1>
          <p className="hero__sub">Every alert, review, audit and query traces back to a file, a line, a symbol, an owner, a commit, a dependency and a risk. Deterministic scan first, AI only over what the scanner can prove.</p>
          <div className="btns">
            <a className="pill pill--solid" href={installGitHubAppHref} rel="noopener">Install the GitHub App</a>
            <Link className="pill pill--ghost" href="/developers"><span className="mono">$ pip install Aletheore</span></Link>
          </div>
          <p className="hero__hint" aria-hidden="true">Scroll to resolve one finding <i><b ref={hint} /></i></p>
        </div>
        <div className="chain" role="group" aria-label="Example: one finding resolved to its evidence. Illustrative data.">
          <div className="chain__head"><span><span className="dot" />Review comment · PR #482</span><span aria-hidden="true">Illustrative</span></div>
          <p className="chain__find">Hardcoded signing secret<small>Flagged on push, before merge</small></p>
          <svg viewBox="0 0 520 470" role="img" aria-label="A line connecting seven evidence nodes: file, line, symbol, owner, commit, dependency, risk.">
            <path d={`M26 ${Y0} V${Y1}`} fill="none" stroke="#C4BEAC" strokeWidth="1.5" strokeDasharray="3 6" />
            <path ref={spine} d={`M26 ${Y0} V${Y1}`} pathLength={1} fill="none" stroke="#A33327" strokeWidth="2" strokeLinecap="round" strokeDasharray="1 1" strokeDashoffset="1" />
            <g ref={rider} transform={`translate(26 ${Y0})`}><circle r="11" fill="#A33327" opacity=".2" /><circle r="4.5" fill="#A33327" /></g>
            {NODES.map(([k, v, n], i) => (
              <g key={k} ref={(el) => { rows.current[i] = el; }} transform={`translate(0 ${Y0 + i * STEP})`}>
                <circle className="ring" cx="26" cy="0" r="9" fill="#fff" stroke="#C4BEAC" strokeWidth="1.5" />
                <circle className="core" cx="26" cy="0" r="4" fill="#A33327" opacity="0" />
                <g className="txt" opacity=".28">
                  <text className="node-key" x="58" y="-8">{k}</text>
                  <text className="node-val" x="58" y="12" style={i === 6 ? { fill: "#A33327", fontWeight: 500 } : undefined}>{v}</text>
                  <text className="node-note" x="58" y="30" opacity="0">{n}</text>
                </g>
              </g>
            ))}
          </svg>
          <div className="chain__foot"><span>Resolved <b ref={resolved}>0</b> / 7</span><span ref={state}>Scanning</span></div>
          <div className="verdict" ref={verdict} aria-hidden="true">Blocks merge</div>
        </div>
      </div>
    </section>
  );
}

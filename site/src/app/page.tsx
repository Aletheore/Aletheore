import Link from "next/link";
import { Cta } from "@/components/site/cta";
import { HeroChain } from "@/components/site/hero-chain";
import { Shead, Section, Stats } from "@/components/site/kit";
import { PlanCards } from "@/components/site/plan-cards";
import { Reel, type ReelCard } from "@/components/site/reel";
import { SubscribedNotice } from "@/components/site/subscribed-notice";
import { Testimonial } from "@/components/sections/testimonial";
import { home } from "@/content/home";
import { brandJsonLd } from "@/data/brand-jsonld";
import ld from "@/data/jsonld.json";
import { pricingHead } from "@/data/pricing";

export const metadata = { alternates: { canonical: "/" } };

const { repos, linux } = home.proof;
const stat = (r: (typeof repos)[number], k: string) => r.stats.find(([l]) => l === k)?.[1] ?? "";
const reel: ReelCard[] = [
  { top: ["Python", repos[0].commit], title: "Django", big: stat(repos[0], "commits scanned"), bigLabel: "commits scanned", rows: [["Modules", stat(repos[0], "modules")], ["Dependency edges", stat(repos[0], "dependency edges")], ["Clusters", stat(repos[0], "clusters")], ["Vulnerabilities", stat(repos[0], "vulnerability findings")]] },
  { top: ["JavaScript", repos[1].commit], title: "Express", big: stat(repos[1], "commits scanned"), bigLabel: "commits scanned", rows: [["Modules", stat(repos[1], "modules")], ["Clusters", stat(repos[1], "clusters")], ["License findings", stat(repos[1], "license findings")], ["Vulnerabilities", stat(repos[1], "vulnerability findings")]] },
  { top: ["Go · stress test", repos[2].commit], title: "Kubernetes", big: stat(repos[2], "dependency edges"), bigLabel: "dependency edges", rows: [["Modules", stat(repos[2], "modules")], ["Clusters", stat(repos[2], "clusters")], ["License findings", stat(repos[2], "license findings")], ["Scan time", `${stat(repos[2], "seconds to scan")} s`]] },
  { top: ["C · the kernel", "full clone"], title: "Linux", big: linux.stats[0].value, bigLabel: "files parsed", rows: [["Dependency edges", linux.stats[3].value], ["Clusters", linux.stats[4].value], ["Commits analyzed", linux.stats[5].value], ["Scan time", linux.stats[8].value]] },
];

export default function Home() {
  return (
    <>
      <SubscribedNotice />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(ld) }} />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(brandJsonLd) }} />
      <HeroChain />
      <div className="strip" aria-label={`${home.evidenceStrip.label} ${home.evidenceStrip.items.join(", ")}`}>
        <div className="strip__row" aria-hidden="true">
          {[0, 1, 2, 3].flatMap((k) => home.evidenceStrip.items.map((i) => <span key={`${k}-${i}`}>{i}</span>))}
        </div>
      </div>

      <Section id="surfaces">
        <Shead eyebrow={home.surfacesIntro.eyebrow} title={<>One evidence layer.<br />Four useful surfaces.</>} intro={home.surfacesIntro.intro} />
        <div className="gr g2">
          {home.surfaces.map((s, i) => (
            <article className="card" data-reveal style={{ "--i": i } as React.CSSProperties} key={s.id}>
              <span className="card__n">0{i + 1}</span><h3>{s.title}</h3><p>{s.body}</p>
              <ul className="ticks">{s.bullets.map((b) => <li key={b}>{b}</li>)}</ul>
            </article>
          ))}
        </div>
      </Section>

      <section className="why" aria-labelledby="why-title">
        <div className="why__in">
          <div data-reveal><span className="eyebrow">{home.why.eyebrow}</span><h2 id="why-title"><s>Summarize.</s><br />Resolve.</h2></div>
          <p data-reveal style={{ "--i": 2 } as React.CSSProperties}>{home.why.body}</p>
        </div>
      </section>

      <Reel id="proof" eyebrow={home.proof.eyebrow} title={<>Scanned for real.<br />Not a mockup.</>} cards={reel}
        intro={<>Four public repositories, scanned by <span className="mono">aletheore scan</span> at pinned commits. Every number is read from that output.</>} />

      <Section id="how">
        <Shead eyebrow={home.teams.eyebrow} title={home.teams.title} />
        <div className="how">
          {home.teams.steps.map((s, i) => (
            <div className="step" data-reveal style={{ "--i": i } as React.CSSProperties} key={s.k}><code>{s.k}</code><h3>{s.title}</h3><p>{s.body}</p></div>
          ))}
        </div>
      </Section>

      <Section id="numbers">
        <Shead eyebrow="Measured, not claimed" title="We publish the rows we lose, too." intro="A public benchmark repo measures Aletheore against other tools. A few of the numbers:" />
        <Stats items={[
          { value: home.proof.toon.stats[0].value, label: "fewer tokens with TOON", sub: "same evidence, measured on our own self-scan" },
          { value: "5-0-2", label: "top-1 wins, losses, ties", sub: "locating code vs RepoWise, 7 corpora" },
          { value: "53%", label: "PR bug recall", sub: "44 human-found bugs, 13 real PRs" },
          { value: "93%", label: "PR review precision", sub: "judged by one blinded judge" },
        ]} />
        <div className="btns">
          <Link className="pill pill--ghost" href="/benchmarks">See every benchmark <span className="arr">→</span></Link>
          <Link className="pill pill--ghost" href="/dogfooding">Read the dogfooding writeup <span className="arr">→</span></Link>
        </div>
      </Section>

      <Section id="plans">
        <Shead eyebrow="Pricing" title={pricingHead.title} intro={pricingHead.intro} />
        <PlanCards />
      </Section>

      <Section id="docs">
        <div className="docs2">
          <div data-reveal>
            <span className="eyebrow">{home.docs.eyebrow}</span>
            <div className="shead" style={{ margin: 0 }}><h2>{home.docs.title}</h2></div>
            <p style={{ color: "var(--muted)", fontSize: "1.08rem", marginTop: "1.2rem" }}>{home.docs.body.split(". ").slice(0, 3).join(". ").replace(/\.?$/, ".")}</p>
          </div>
          <ul className="dlist">
            {home.docs.points.map((p, i) => <li data-reveal style={{ "--i": i } as React.CSSProperties} key={p.title}><b>{p.title}</b><span>{p.body}</span></li>)}
          </ul>
        </div>
      </Section>

      <Testimonial />
      <Cta />
    </>
  );
}

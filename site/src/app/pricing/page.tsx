import type { Metadata } from "next";
import { Cta } from "@/components/site/cta";
import { Bars, Chip, PageHero, Section, Shead, Small } from "@/components/site/kit";
import { PlanCards } from "@/components/site/plan-cards";
import ld from "@/data/jsonld.json";
import { credit, enterprise, footnotes, installNote, pricingHead, proofChips } from "@/data/pricing";

export const metadata: Metadata = {
  title: "Pricing",
  description:
    "Free local CLI forever. Flash Lite is $6/mo and Flash is $15/mo for automatic PR reviews on $3 and $8 of AI credit. AIR is $40/mo with $24 of credit, audits, AIRview, AI Docs, endpoint monitoring and team seats.",
  alternates: { canonical: "/pricing" },
};

export default function PricingPage() {
  const max = Math.max(...credit.meters.map((m) => m.value));
  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(ld) }} />
      <PageHero eyebrow={pricingHead.eyebrow} title={<>Free where it can be.<br />Paid where <span className="serif">AI</span> actually runs.</>} intro={pricingHead.intro}
        meta={proofChips.map((c) => <Chip key={c}>{c}</Chip>)} />
      <section className="section section--flush">
        <PlanCards />
        <Small>{installNote}</Small>
      </section>

      <Section id="credit">
        <Shead eyebrow={credit.eyebrow} title={credit.title} intro={credit.intro} />
        <Bars title="Monthly AI credit included, in dollars" max={max} rows={credit.meters.map((m, i, a) => ({ label: m.label, note: m.note, v: m.value, display: m.display, ours: i === a.length - 1 }))} />
        <Small>{credit.note}</Small>
      </Section>

      <section className="section">
        <div className="fnotes">
          {footnotes.map((f) => <p key={f.mark} data-reveal><sup>{f.mark}</sup><strong>{f.title}</strong> {f.body}</p>)}
        </div>
      </section>

      <Section id="enterprise">
        <div className="ent" data-reveal>
          <div><span className="eyebrow">{enterprise.eyebrow}</span><div className="shead" style={{ margin: 0 }}><h2>{enterprise.title}</h2></div><p style={{ marginTop: "1rem" }}>{enterprise.body}</p></div>
          <a className="pill pill--solid" href={enterprise.cta.href}>{enterprise.cta.label}</a>
        </div>
      </Section>
      <Cta />
    </>
  );
}

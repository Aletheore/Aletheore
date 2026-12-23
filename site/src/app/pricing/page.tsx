import type { Metadata } from "next";
import Link from "next/link";
import { Cta } from "@/components/site/cta";
import { PageHero, Section, Shead, Small } from "@/components/site/kit";
import { customerSignInHref } from "@/data/site-links";
import { closed, paidPlans, REVIEWS_END } from "@/data/pricing";

export const metadata: Metadata = {
  title: "Plans",
  description: `Aletheore's hosted plans are closed to new customers, and PR reviews end on ${REVIEWS_END}. The CLI, MCP server and GitHub Action stay free.`,
  alternates: { canonical: "/pricing" },
};

export default function PricingPage() {
  return (
    <>
      <PageHero eyebrow={closed.eyebrow} title={closed.title} intro={closed.intro} meta={<p>{closed.free}</p>} />
      <Section id="existing">
        <Shead eyebrow="Existing customers" title={closed.existingTitle} intro={closed.existing} />
        <div className="gr g3">
          {paidPlans.map((plan) => (
            <article className="card" key={plan.id}>
              <h3>{plan.name}</h3>
              <p>{plan.price}{plan.priceNote}{plan.yearlyPrice ? ` or ${plan.yearlyPrice}/year` : ""}</p>
              <p>{plan.desc}</p>
            </article>
          ))}
        </div>
        <Small>Manage your plan in the <a href={customerSignInHref} className="fn" rel="noopener">hosted app</a>. See the <Link href="/refund" className="fn">refund and cancellation policy</Link>, or email <a href="mailto:support@aletheore.com" className="fn">support@aletheore.com</a> with any question.</Small>
      </Section>
      <Cta />
    </>
  );
}

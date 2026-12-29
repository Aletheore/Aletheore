import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import legal from "@/data/legal.json";

export const metadata: Metadata = {
  title: "Refund Policy",
  description: "How to ask for a refund on a past Aletheore purchase. Nothing is for sale now; Paddle handled every past payment.",
  alternates: { canonical: "/refund" },
};

export default function Page() {
  const p = legal.refund;
  return <LegalPage title={p.title} updated={p.updated} html={p.html} />;
}

import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import legal from "@/data/legal.json";

export const metadata: Metadata = {
  title: "Terms of Service",
  description: "Terms for the Aletheore website and its free, open-source tools, which are licensed under the AGPL-3.0.",
  alternates: { canonical: "/terms" },
};

export default function Page() {
  const p = legal.terms;
  return <LegalPage title={p.title} updated={p.updated} html={p.html} />;
}

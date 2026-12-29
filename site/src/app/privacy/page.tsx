import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import legal from "@/data/legal.json";

export const metadata: Metadata = {
  title: "Privacy Policy",
  description: "What the Aletheore CLI and this website send, to whom, and how to turn it off. Your source code stays on your machine unless you choose an AI provider.",
  alternates: { canonical: "/privacy" },
};

export default function Page() {
  const p = legal.privacy;
  return <LegalPage title={p.title} updated={p.updated} html={p.html} />;
}

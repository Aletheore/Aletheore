import type { Metadata } from "next";
import { Repos } from "@/components/labs/sections";
import { labs } from "@/content/labs";

export const metadata: Metadata = {
  title: "Open Source",
  description: `Where to find the Aletheore CLI, Penteli and our benchmarks. ${labs.openSource.body}`,
  alternates: { canonical: "/open-source" },
};

export default function OpenSourcePage() {
  return <div className="lab"><Repos heading="h1" /></div>;
}

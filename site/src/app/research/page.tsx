import type { Metadata } from "next";
import Link from "next/link";
import { Work } from "@/components/labs/sections";
import { labs } from "@/content/labs";

export const metadata: Metadata = {
  title: "Research",
  description: labs.research.body,
  alternates: { canonical: "/research" },
};

export default function ResearchPage() {
  return (
    <div className="lab">
      <section className="lab-band lab-band--first">
        <div className="lab-in">
          <h1>{labs.research.title}</h1>
          <p className="lab-sub">{labs.research.body}</p>
          <Work />
          <div className="btns">
            <Link className="pill pill--solid" href="/models/penteli">See Penteli</Link>
            <Link className="pill pill--ghost" href="/benchmarks">CLI benchmarks</Link>
          </div>
        </div>
      </section>
    </div>
  );
}

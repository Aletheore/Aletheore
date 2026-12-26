import type { Metadata } from "next";
import { Cta } from "@/components/site/cta";
import { ChangelogList } from "@/components/site/changelog-list";
import { Chip, PageHero } from "@/components/site/kit";
import { changelogEntries } from "@/data/changelog";

export const metadata: Metadata = {
  title: "Changelog",
  description:
    "A dated history of customer-facing changes to Aletheore, including every security issue found and fixed, with how long each one took to fix.",
  alternates: { canonical: "/changelog" },
};

export default function ChangelogPage() {
  const security = changelogEntries.filter((e) => e.tags.includes("security")).length;
  return (
    <>
      <PageHero eyebrow="Dated, not curated" title={<>What changed, including <span className="serif">what went wrong</span>.</>}
        intro="Customer-facing changes only, not a raw commit log. A security issue is only listed here once the fix is already live, never while it is still open."
        meta={<><Chip>{changelogEntries.length} entries</Chip><Chip tone="stamp">{security} security</Chip></>} />
      <ChangelogList />
      <Cta />
    </>
  );
}

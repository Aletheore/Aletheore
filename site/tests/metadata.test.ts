import { describe, expect, it } from "vitest";
import { brandJsonLd } from "@/data/brand-jsonld";
import ld from "@/data/jsonld.json";
import { siteMetadata as metadata } from "@/lib/site-metadata";

describe("homepage metadata", () => {
  it("describes the product with the same words as the GitHub repo", () => {
    expect(metadata.title).toMatchObject({ default: "Aletheore | Open-Source Code Intelligence for AI Agents and PR Review" });
    expect(metadata.description).toMatch(/^Open-source code intelligence for AI agents and PR review\./);
  });
  it("links the website to the organization behind it", () => {
    const [organization, website] = brandJsonLd["@graph"];
    expect(organization).toMatchObject({ "@type": "Organization", name: "Aletheore" });
    expect(organization.sameAs).toContain("https://github.com/Aletheore");
    expect(website).toMatchObject({ "@type": "WebSite", publisher: { "@id": organization["@id"] } });
  });
  it("uses the canonical www host", () => {
    expect(String(metadata.metadataBase)).toBe("https://www.aletheore.com/");
  });
  it("keeps the three published offers with their prices", () => {
    const prices = Object.fromEntries((ld.offers as { name: string; price: string }[]).map((o) => [o.name, o.price]));
    expect(prices).toMatchObject({ "Aletheore Community": "0", "Aletheore Flash": "15", "Aletheore AIR": "40" });
  });
});

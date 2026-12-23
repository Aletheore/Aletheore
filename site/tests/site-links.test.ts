import { describe, expect, it } from "vitest";
import { footerColumns, followOptions, getStartedHref, internalPaths, navLinks } from "@/data/site-links";

const all = [...navLinks, ...footerColumns.flatMap((c) => c.links)];

describe("site links", () => {
  it("never links to .html pages", () => {
    for (const l of all) expect(l.href.endsWith(".html")).toBe(false);
  });
  it("internal links point at real pages", () => {
    for (const l of all.filter((x) => !x.external && !x.href.startsWith("mailto:"))) {
      expect(internalPaths).toContain(l.href);
    }
  });
  it("external links are https or mailto", () => {
    for (const l of all.filter((x) => x.external)) expect(l.href).toMatch(/^(https:\/\/|mailto:)/);
  });
  it("footer keeps the four columns", () => {
    expect(footerColumns.map((c) => c.title)).toEqual(["Product", "Community", "Legal", "Contact"]);
  });
  it("follow options are LinkedIn and Instagram with the real URLs", () => {
    expect(followOptions.map((o) => o.href)).toEqual([
      "https://www.linkedin.com/company/aletheore",
      "https://www.instagram.com/aletheore/",
    ]);
  });
  it("get started goes to the CLI quickstart, and existing customers can still reach the app", () => {
    expect(getStartedHref).toBe("/developers#quickstart");
    expect(all.map((l) => l.href)).toContain("https://app.aletheore.com/");
  });
});

import { prefetchFor } from "@/data/site-links";
describe("closed PR reviews", () => {
  it("offers no app install, checkout or plans link in the navigation", () => {
    for (const l of all) expect(l.href).not.toMatch(/apps\/aletheore|subscribe|\/pricing|\/pr-reviews/);
  });
});
describe("prefetchFor", () => {
  it("prefetches pages that exist and skips ones that do not yet", () => {
    expect(prefetchFor("/pricing")).toBeUndefined();
    expect(prefetchFor("/benchmarks#pr-review-head-to-head")).toBeUndefined();
    expect(prefetchFor("/status")).toBeUndefined();
    expect(prefetchFor("/not-a-page")).toBe(false);
  });
});

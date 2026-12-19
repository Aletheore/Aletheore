import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { HallbookLookup } from "@/components/site/hallbook-lookup";

describe("HallbookLookup", () => {
  it("renders the fallback for an unknown query", () => {
    const html = renderToStaticMarkup(createElement(HallbookLookup, { queries: ["unknown"], examples: {} }));
    expect(html).toContain("Nothing fits.");
  });

  it("renders the fallback when there are no queries", () => {
    const html = renderToStaticMarkup(createElement(HallbookLookup, { queries: [], examples: {} }));
    expect(html).toContain("Nothing fits.");
    expect(html).toContain("low confidence");
  });
});

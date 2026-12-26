import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetModules();
});

describe("marketing sitemap", () => {
  it("lists unique canonical URLs for the public pages, including launched products", async () => {
    vi.stubEnv("NEXT_PUBLIC_HALLBOOK_LAUNCHED", "1");
    vi.stubEnv("NEXT_PUBLIC_COUNCIL_LAUNCHED", "1");
    const { default: sitemap } = await import("../src/app/sitemap");
    const urls = sitemap().map(({ url }) => url);
    expect(new Set(urls).size).toBe(urls.length);
    expect(urls.every((url) => new URL(url).origin === "https://www.aletheore.com")).toBe(true);
    expect(urls).toEqual(expect.arrayContaining([
      "https://www.aletheore.com/",
      "https://www.aletheore.com/pr-reviews",
      "https://www.aletheore.com/developers",
      "https://www.aletheore.com/guides/python-change-impact",
      "https://www.aletheore.com/hallbook",
      "https://www.aletheore.com/council",
    ]));
  });

  it.each([
    ["NEXT_PUBLIC_HALLBOOK_LAUNCHED", "/hallbook", "/council"],
    ["NEXT_PUBLIC_COUNCIL_LAUNCHED", "/council", "/hallbook"],
  ])("excludes only the unlaunched page when %s is off", async (flag, hidden, visible) => {
    vi.stubEnv("NEXT_PUBLIC_HALLBOOK_LAUNCHED", "1");
    vi.stubEnv("NEXT_PUBLIC_COUNCIL_LAUNCHED", "1");
    vi.stubEnv(flag, "0");
    const { default: sitemap } = await import("../src/app/sitemap");
    const urls = sitemap().map(({ url }) => url);
    expect(urls).not.toContain(`https://www.aletheore.com${hidden}`);
    expect(urls).toContain(`https://www.aletheore.com${visible}`);
  });
});

import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import legal from "@/data/legal.json";
import { internalPaths } from "@/data/site-links";
import scripts from "@/lib/companion/limit-scripts.json";

const h2 = (html: string) => (html.match(/<h2>/g) ?? []).length;

describe("ported policy pages", () => {
  it("keep every section of the published pages", () => {
    expect(h2(legal.privacy.html)).toBe(6);
    expect(h2(legal.terms.html)).toBe(6);
    expect(h2(legal.refund.html)).toBe(4);
    expect(h2(legal.security.html)).toBe(7);
  });
  it("state the website assistant's data handling, with retention matching the limiter's real TTLs", () => {
    const html = legal.privacy.html;
    expect(html).toContain("<h2>Theo, the website assistant</h2>");
    expect(html).not.toContain("The website assistant</h2>");
    // The policy must say what the Redis scripts actually do: the per-network hash key lives 48 hours and the
    // per-question cost record 90 days. If a TTL changes, this fails until the copy is updated too.
    // Tolerant of quote style, spacing and multi-digit key indexes, so a cosmetic reformat of the script cannot hide the TTLs.
    const ttls = [...scripts.RESERVE_SCRIPT.matchAll(/["']EXPIRE["']\s*,\s*KEYS\[\d+\]\s*,\s*(\d+)/g)].map((m) => Number(m[1]));
    expect(ttls.length, "no EXPIRE calls found in the reserve script; update this test's parser, not the policy").toBeGreaterThan(0);
    expect(ttls).toContain(48 * 60 * 60);
    expect(ttls).toContain(90 * 24 * 60 * 60);
    expect(html).toContain("up to 48 hours");
    expect(html).toContain("for 90 days");
    expect(html).toContain("do not store your questions");
    expect(html).toContain("keyed hash");
    expect(html).toContain("IndieRouter does not retain prompts or use them to train models");
  });
  it("keep the dated headers and the 14-day refund window", () => {
    expect(legal.privacy.updated).toBe("Last updated: December 2026");
    expect(legal.terms.updated).toBe("Last updated: November 2026");
    expect(legal.refund.html).toContain("14 days");
  });
  it("state the GitHub App permissions the App actually holds (checked against GitHub's public apps API on 2026-09-27)", () => {
    const h = legal.security.html;
    expect(h).toContain("repository contents (read and write)");
    expect(h).toContain("checks (write)");
    expect(h).toContain("pull requests (write)");
    expect(h).toContain("aletheore/docs-update");
    expect(h).not.toContain("repository contents (read),");
  });
  it("state the current prices in the terms", () => {
    expect(legal.terms.html).toContain("$15/month");
    expect(legal.terms.html).toContain("$40/month or $400/year");
    expect(legal.terms.html).toContain("$6.99/month");
  });
  it("disclose the free-tier provider on the privacy page (PR 811)", () => {
    expect(legal.privacy.html).toContain("indierouter.ai");
  });
  it("name the provider that carries Flash review, and drop the retired review providers", () => {
    const html = legal.privacy.html.replace(/\s+/g, " ");
    expect(html).toContain("openrouter.ai");
    expect(html).toContain("Gemini 4 Hydrogen (Google) for Flash and AIR");
    expect(html).toContain("Muse Ember (Meta) for Flash Lite");
    expect(html).toContain("strict zero-data-retention routing");
    expect(html).toContain("Every request sets OpenRouter's data-collection setting to deny, which limits routing to providers that state they do not collect or train on prompts.");
    expect(html).toContain("If OpenRouter is unavailable the review fails; we do not fall back to a different gateway.");
    // Flash review no longer runs on IndieRouter or falls back to OpenAI and DeepSeek; the old free-tier chain is gone too.
    expect(html).not.toContain("our provider for Flash review is");
    expect(html).not.toContain("Flash review falls back");
    expect(html).not.toContain("Groq, Google (Gemini)");
    expect(html).not.toContain("Thesean");
    expect(html).toContain("up to 20 Flash Lite reviews a month");
  });
  it("link internally by clean paths, never .html", () => {
    for (const p of Object.values(legal)) {
      expect(p.html).not.toMatch(/href="[a-z]+\.html"/);
      for (const m of p.html.matchAll(/href="(\/[^"]*)"/g)) expect(internalPaths as readonly string[]).toContain(m[1]);
    }
  });
  it("carry no em or en dashes", () => {
    expect(JSON.stringify(legal)).not.toMatch(/[–—]/);
    for (const f of ["dogfooding", "status"]) expect(readFileSync(`src/app/${f}/page.tsx`, "utf8")).not.toMatch(/[–—]/);
  });
});

describe("routes", () => {
  it("have a page for every internal path", () => {
    for (const p of internalPaths) {
      const dir = p === "/" ? "src/app/page.tsx" : `src/app${p}/page.tsx`;
      expect(() => readFileSync(dir, "utf8"), p).not.toThrow();
    }
  });
});

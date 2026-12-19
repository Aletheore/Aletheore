import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("../src/app/globals.css", import.meta.url), "utf8");
const raw = (name: string) => css.match(new RegExp(`--color-${name}:\\s*([^;]+);`))?.[1]?.trim() ?? "";
// Colour tokens are either a literal hex or var(--c-x), which :root defines as a hex.
const token = (name: string): string => {
  const v = raw(name);
  const ref = v.match(/^var\(--(c-[a-z0-9-]+)\)$/)?.[1];
  const hex = ref ? css.match(new RegExp(`--${ref}:\\s*(#[0-9A-Fa-f]{6})`))?.[1] : v.match(/^#[0-9A-Fa-f]{6}$/)?.[0];
  return hex?.toUpperCase() ?? "";
};
const lum = (hex: string) => {
  const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const contrast = (a: string, b: string) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

describe("the light paper theme", () => {
  it("is the light paper theme: stone paper, ink text and one stamp red", () => {
    expect(token("paper")).toBe("#F7F5F2");
    expect(token("stamp")).toBe("#A33327");
    expect(token("error")).toBe("#A33327");
    expect(css).toContain("color-scheme: light");
  });
  it("keeps every text colour readable on the page and raised backgrounds", () => {
    for (const fg of ["ink", "muted", "faint", "stamp", "success", "needs"]) {
      for (const bg of ["paper", "raised"]) {
        expect(contrast(token(fg), token(bg)), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
      }
    }
    expect(contrast(token("error"), token("error-soft"))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(token("needs"), token("needs-soft"))).toBeGreaterThanOrEqual(4.5);
  });
  it("leaves no hard-coded light-page colours behind in the components", () => {
    const files = ["src/components/ui/dialog.tsx", "src/components/site/status-board.tsx", "src/components/site/subscribed-notice.tsx"];
    for (const f of files) {
      const s = readFileSync(new URL(`../${f}`, import.meta.url), "utf8");
      expect(s, f).not.toMatch(/#EAF1EA|#FBF1DD|#DCEBDD|#ffffff|#16140f/i);
    }
  });
});

import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { plans } from "@/data/pricing";
import { TIERS } from "@/lib/pricing";

// The pricing page shows published prices and checkout charges the Paddle price behind a priceId. Nothing can ask
// Paddle from CI, so what can be checked is that every copy of a published price on the site agrees, and that each
// paid plan is wired to a checkout tier. A price edited in one place and not the others fails here.
const llms = readFileSync(join(__dirname, "../public/llms.txt"), "utf8");
const paid = plans.filter((p) => p.price !== "$0");

describe("published prices agree across the site", () => {
  it("lists every paid plan price in llms.txt next to its name", () => {
    for (const plan of paid) {
      // the heading is "**Aletheore <name>: <price>/month**"; match it whole so "Flash" cannot match the "Flash Lite" line
      expect(llms, `llms.txt has no matching price for ${plan.name}`).toContain(`**Aletheore ${plan.name}: ${plan.price}/month**`);
    }
  });

  it("states the yearly price of AIR in llms.txt when the plan card has one", () => {
    const air = plans.find((p) => p.id === "air");
    expect(air?.yearlyPrice).toBeTruthy();
    expect(llms).toContain(`${air?.yearlyPrice}/year`);
  });

  it("wires every paid plan to a checkout tier with a Paddle price id", () => {
    for (const plan of paid) {
      const key = plan.cta.subscribe as keyof typeof TIERS;
      expect(key, `${plan.name} has no checkout tier`).toBeTruthy();
      expect(TIERS[key].priceId.month).toMatch(/^pri_[0-9a-z]{26}$/);
    }
    expect(TIERS.air.priceId.year).toMatch(/^pri_[0-9a-z]{26}$/);
  });

  it("uses a different Paddle price id for every plan and interval", () => {
    const ids = Object.values(TIERS).flatMap((t) => Object.values(t.priceId));
    expect(new Set(ids).size).toBe(ids.length);
  });
});

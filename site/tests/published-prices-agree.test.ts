import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import legal from "@/data/legal.json";
import { plans } from "@/data/pricing";

const paidPlans = plans.filter((plan) => plan.id !== "community");

// Existing customers still pay these prices, so every copy on the site has to agree.
const llms = readFileSync(join(__dirname, "../public/llms.txt"), "utf8");

describe("published prices agree across the site", () => {
  it("lists every paid plan price in llms.txt and the terms", () => {
    for (const plan of paidPlans) {
      // Match the whole heading so "Flash" cannot match the "Flash Lite" line.
      expect(llms, `llms.txt has no matching price for ${plan.name}`).toContain(`**Aletheore ${plan.name}: ${plan.price}/month**`);
      expect(legal.terms.html, `the terms have no matching price for ${plan.name}`).toContain(`Aletheore ${plan.name} (${plan.price}/month`);
    }
  });
  it("states the yearly price of AIR in both", () => {
    const yearly = `${paidPlans.find((p) => p.id === "air")?.yearlyPrice}/year`;
    expect(llms).toContain(yearly);
    expect(legal.terms.html).toContain(yearly);
  });
});

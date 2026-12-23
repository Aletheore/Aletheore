import { describe, expect, it } from "vitest";
import ld from "@/data/jsonld.json";
import { closed, plans } from "@/data/pricing";
import { changelogEntries } from "@/data/changelog";

const flat = JSON.stringify({ plans, closed });

describe("closed plans", () => {
  it("keeps the prices existing customers pay", () => {
    expect(plans.map((p) => [p.name, p.price])).toEqual([["Community", "$0"], ["Flash Lite", "$6"], ["Flash", "$15"], ["AIR", "$40"]]);
    expect(plans.find((p) => p.id === "air")?.yearlyPrice).toBe("$400");
  });
  it("gives the end date existing users were told, from the assistant and in the changelog", () => {
    expect(closed.intro).toContain("15 January 2027");
    expect(changelogEntries.some((e) => e.title.includes("15 January 2027"))).toBe(true);
  });
  it("carries no em or en dashes", () => {
    expect(flat).not.toMatch(/[–—]/);
  });
  it("never names a model behind a plan", () => {
    expect(flat).not.toMatch(/haiku|claude|gpt|sol\b|anthropic|openai|sonnet|opus|deepseek|glm|qwen|gemini|mistral|one model/i);
  });
  it("lists no hosted feature in the structured data", () => {
    expect(JSON.stringify(ld)).not.toMatch(/Flash|GitHub App|AIRview/);
  });
});

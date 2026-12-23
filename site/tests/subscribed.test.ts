import { describe, expect, it } from "vitest";
import { subscribedPlan, SUBSCRIBED_PLAN_NAMES } from "@/lib/subscribed";

describe("return from a hosted checkout", () => {
  it("recognizes the return from a Flash Lite checkout and names the plan the customer bought", () => {
    expect(subscribedPlan("?subscribed=lite")).toBe("lite");
    expect(SUBSCRIBED_PLAN_NAMES.lite).toBe("Aletheore Flash Lite");
    expect(SUBSCRIBED_PLAN_NAMES.flash).toBe("Aletheore Flash");
    expect(subscribedPlan("?subscribed=LITE")).toBeNull();
  });
  it("recognizes the return from a Flash checkout", () => {
    expect(subscribedPlan("?subscribed=flash")).toBe("flash");
    expect(subscribedPlan("?subscribed=air")).toBeNull();
    expect(subscribedPlan("")).toBeNull();
  });
});

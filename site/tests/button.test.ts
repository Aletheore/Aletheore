import { describe, expect, it } from "vitest";
import { buttonVariants } from "@/components/ui/button";

describe("buttonVariants", () => {
  it("primary is the accent with dark text", () => {
    const c = buttonVariants({ variant: "primary" });
    expect(c).toContain("bg-accent");
    expect(c).toContain("text-on-accent");
  });
  it("secondary has the strong line border", () => {
    expect(buttonVariants({ variant: "secondary" })).toContain("border-line-strong");
  });
  it("small size tightens padding", () => {
    expect(buttonVariants({ size: "sm" })).toContain("px-3");
  });
  it("defaults to primary md", () => {
    const c = buttonVariants({});
    expect(c).toContain("bg-accent");
    expect(c).toContain("px-4");
  });
});

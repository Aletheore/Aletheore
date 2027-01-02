// Aletheore runs no hosted service. Nothing on the site may call the old server, sell a plan or name a removed command.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import ld from "@/data/jsonld.json";
import { changelogEntries } from "@/data/changelog";

const files = (dir: string): string[] =>
  readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? files(join(dir, e.name)) : [join(dir, e.name)]));
// The changelog and the benchmark tables are records of what was true at the time.
const live = files("src").filter((f) => /\.(tsx?|json|css)$/.test(f) && !/changelog\.ts$|graph\.json$|benchmarks-tables\.json$/.test(f));

describe("no hosted service", () => {
  it("never points at the old server", () => {
    for (const f of [...live, "public/llms.txt", "next.config.ts", ".env.example"]) {
      expect(readFileSync(f, "utf8"), f).not.toMatch(/app\.aletheore\.com|registry\.aletheorecouncil\.com/);
    }
  });
  it("names no removed command, tool or plan", () => {
    for (const f of [...live, "public/llms.txt"]) {
      expect(readFileSync(f, "utf8"), f).not.toMatch(/aletheore login|--managed|managed_audit|Flash Lite|\/month/);
    }
  });
  it("tells visitors in the changelog that it ended, and what stays", () => {
    const entry = changelogEntries.find((e) => e.title.startsWith("The hosted Aletheore service is ending"));
    expect(entry?.body).toContain("sooner");
    expect(entry?.body).toContain("support@aletheore.com");
  });
  it("lists no hosted feature in the structured data", () => {
    expect(JSON.stringify(ld)).not.toMatch(/Flash|GitHub App|AIRview/);
  });
});

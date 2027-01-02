import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { chromeCandidates, findChromeExecutable } from "../scripts/chrome-lookup.mjs";
import * as frames from "../scripts/e2e-frames.mjs";
import * as nav from "../scripts/e2e-nav.mjs";

describe("chrome-lookup", () => {
  it("prefers CHROME, then CHROME_BIN, then CHROME_PATH, over platform defaults", () => {
    const candidates = chromeCandidates(
      { CHROME: "/custom/chrome", CHROME_BIN: "/bin/chrome", CHROME_PATH: "/path/chrome" },
      "linux",
    );
    expect(candidates.slice(0, 3)).toEqual(["/custom/chrome", "/bin/chrome", "/path/chrome"]);
    expect(candidates).toContain("/usr/bin/google-chrome");
  });

  it("ignores blank env overrides", () => {
    expect(chromeCandidates({ CHROME: "  ", CHROME_BIN: "" }, "darwin")[0]).toContain("Google Chrome");
  });

  it("returns the first candidate that exists", () => {
    expect(
      findChromeExecutable({
        env: { CHROME_BIN: "/missing/chrome" },
        platform: "linux",
        pathExists: (candidate) => candidate === "/usr/bin/chromium",
      }),
    ).toBe("/usr/bin/chromium");
  });

  it("skips a candidate that is a directory", () => {
    const dir = mkdtempSync(join(tmpdir(), "chrome-lookup-"));
    try {
      const binary = join(dir, "chrome");
      writeFileSync(binary, "");
      expect(findChromeExecutable({ env: { CHROME: dir, CHROME_BIN: binary }, platform: "linux" })).toBe(binary);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("throws with the env names when nothing exists", () => {
    expect(() => findChromeExecutable({ env: {}, platform: "linux", pathExists: () => false })).toThrow(
      /set CHROME, CHROME_BIN, or CHROME_PATH/,
    );
  });

  it("is the single implementation re-exported by e2e-nav and e2e-frames", () => {
    expect(nav.chromeCandidates).toBe(chromeCandidates);
    expect(nav.findChromeExecutable).toBe(findChromeExecutable);
    expect(frames.chromeCandidates).toBe(chromeCandidates);
    expect(frames.findChromeExecutable).toBe(findChromeExecutable);
  });
});

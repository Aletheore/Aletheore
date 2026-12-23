import { describe, expect, it } from "vitest";
import { chromeCandidates, findChromeExecutable } from "../scripts/e2e-frames.mjs";

describe("e2e-frames Chrome resolution", () => {
  it("checks CHROME, CHROME_BIN, and CHROME_PATH ahead of platform defaults", () => {
    const list = chromeCandidates(
      { CHROME: "/custom/chrome", CHROME_BIN: "/custom/bin", CHROME_PATH: "/custom/path" },
      "linux",
    );
    expect(list.slice(0, 3)).toEqual(["/custom/chrome", "/custom/bin", "/custom/path"]);
  });

  it("includes platform-specific fallbacks for win32, darwin, and linux", () => {
    const winCandidates = chromeCandidates(
      { PROGRAMFILES: "D:/Programs", LOCALAPPDATA: "C:/Users/me/AppData/Local" },
      "win32",
    ).map((p) => p.replace(/\\/g, "/"));
    expect(winCandidates).toEqual([
      "D:/Programs/Google/Chrome/Application/chrome.exe",
      "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
      "C:/Users/me/AppData/Local/Google/Chrome/Application/chrome.exe",
    ]);

    expect(chromeCandidates({}, "darwin")).toContain("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
    expect(chromeCandidates({}, "linux")).toContain("/usr/bin/google-chrome");
  });

  it("picks the first existing candidate and throws cleanly when none exist", () => {
    const found = findChromeExecutable({
      env: { CHROME_BIN: "/bin/my-chrome" },
      platform: "linux",
      pathExists: (p) => p === "/bin/my-chrome",
    });
    expect(found).toBe("/bin/my-chrome");

    expect(() =>
      findChromeExecutable({ env: {}, platform: "linux", pathExists: () => false }),
    ).toThrow(/Set CHROME, CHROME_BIN, or CHROME_PATH/i);
  });
});

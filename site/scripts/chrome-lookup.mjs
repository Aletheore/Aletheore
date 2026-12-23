// Shared Chrome/Chromium lookup for the site E2E scripts (#2136).
// Previously copy-pasted into e2e-nav.mjs and e2e-frames.mjs, with
// near-copies in e2e-companion.mjs and e2e-mobile-graph.mjs. Env
// overrides (CHROME, CHROME_BIN, CHROME_PATH) win over platform defaults.
import { existsSync } from "node:fs";
import { join } from "node:path";

export function chromeCandidates(env = process.env, platform = process.platform) {
  const fromEnv = [env.CHROME, env.CHROME_BIN, env.CHROME_PATH].filter(
    (value) => typeof value === "string" && value.trim().length > 0,
  );
  if (platform === "darwin") {
    return [
      ...fromEnv,
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
      "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ];
  }
  if (platform === "win32") {
    const roots = [env.PROGRAMFILES, env["PROGRAMFILES(X86)"], env.LOCALAPPDATA].filter(
      (value) => typeof value === "string" && value.trim().length > 0,
    );
    return [
      ...fromEnv,
      ...roots.map((root) => join(root, "Google", "Chrome", "Application", "chrome.exe")),
    ];
  }
  return [...fromEnv, "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
}

export function findChromeExecutable({ env = process.env, platform = process.platform, pathExists = existsSync } = {}) {
  const found = chromeCandidates(env, platform).find((candidate) => pathExists(candidate));
  if (!found) {
    throw new Error("Chrome/Chromium executable not found. Set CHROME, CHROME_BIN, or CHROME_PATH.");
  }
  return found;
}

// Shared Chrome/Chromium lookup for the site E2E scripts (#2136).
// This is the exact logic previously copy-pasted into e2e-nav.mjs and
// e2e-frames.mjs; e2e-companion.mjs and e2e-mobile-graph.mjs now use it too.
import { statSync } from "node:fs";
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
    return [
      ...fromEnv,
      join(env.PROGRAMFILES ?? "C:/Program Files", "Google/Chrome/Application/chrome.exe"),
      join(env["PROGRAMFILES(X86)"] ?? "C:/Program Files (x86)", "Google/Chrome/Application/chrome.exe"),
      ...(env.LOCALAPPDATA ? [join(env.LOCALAPPDATA, "Google/Chrome/Application/chrome.exe")] : []),
    ];
  }
  return [...fromEnv, "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
}

// A directory exists but cannot be launched, so it must not end the search.
function isFile(path) {
  try {
    return statSync(path).isFile();
  } catch {
    return false;
  }
}

export function findChromeExecutable({ env = process.env, platform = process.platform, pathExists = isFile } = {}) {
  const found = chromeCandidates(env, platform).find((candidate) => pathExists(candidate));
  if (!found) {
    throw new Error("Could not find Chrome or Chromium; set CHROME, CHROME_BIN, or CHROME_PATH.");
  }
  return found;
}

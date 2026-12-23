import { existsSync } from "node:fs";

/**
 * Shared Chrome/Chromium lookup for the site E2E scripts (#2136).
 *
 * Env overrides win in this order: CHROME, CHROME_BIN, CHROME_PATH.
 * That covers every name the individual scripts used before, so existing
 * setups keep working. Platform defaults follow.
 */
export function chromeCandidates(env = process.env, platform = process.platform) {
  const fromEnv = [env.CHROME, env.CHROME_BIN, env.CHROME_PATH]
    .filter((value) => typeof value === "string" && value.trim().length > 0)
    .map((value) => value.trim());
  const defaults =
    platform === "darwin"
      ? [
          "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
          "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
      : platform === "win32"
        ? [
            `${env.PROGRAMFILES ?? "C:\\Program Files"}\\Google\\Chrome\\Application\\chrome.exe`,
            `${env["PROGRAMFILES(X86)"] ?? "C:\\Program Files (x86)"}\\Google\\Chrome\\Application\\chrome.exe`,
            `${env.LOCALAPPDATA ?? ""}\\Google\\Chrome\\Application\\chrome.exe`,
          ]
        : ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
  return [...fromEnv, ...defaults];
}

export function findChromeExecutable(env = process.env, platform = process.platform, exists = existsSync) {
  return chromeCandidates(env, platform).find((candidate) => exists(candidate));
}

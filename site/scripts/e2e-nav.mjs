// Regression check for two dev-mode issues: hydration warnings from browser extensions that edit <body> (Grammarly),
// and removeChild errors when counters or the pinned scene unmount during client-side navigation.
// Run against `npm run dev` (dev mode prints the warnings) with the server on :3100.
import puppeteer from "puppeteer-core";
import { existsSync, realpathSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export function chromeCandidates(env = process.env, platform = process.platform) {
  const fromEnv = [env.CHROME, env.CHROME_BIN, env.CHROME_PATH].filter((v) => typeof v === "string" && v.trim() !== "");
  const defaults = platform === "darwin"
    ? ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    : platform === "win32"
      ? [
          join(env.PROGRAMFILES ?? "C:/Program Files", "Google/Chrome/Application/chrome.exe"),
          join(env["PROGRAMFILES(X86)"] ?? "C:/Program Files (x86)", "Google/Chrome/Application/chrome.exe"),
          ...(env.LOCALAPPDATA ? [join(env.LOCALAPPDATA, "Google/Chrome/Application/chrome.exe")] : []),
        ]
      : ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"];
  return [...fromEnv, ...defaults];
}

export function findChromeExecutable({ env = process.env, platform = process.platform, pathExists = existsSync } = {}) {
  const match = chromeCandidates(env, platform).find((candidate) => pathExists(candidate));
  if (!match) {
    throw new Error("Could not find Chrome or Chromium; set CHROME, CHROME_BIN, or CHROME_PATH.");
  }
  return match;
}

export async function main() {
  const executablePath = findChromeExecutable();
  const BASE = process.env.BASE ?? "http://localhost:3100";
  const b = await puppeteer.launch({ executablePath, headless: "new", args: ["--no-sandbox"] });
  const msgs = [];
  try {
    const p = await b.newPage();
    await p.setViewport({ width: 1440, height: 900 });
    p.on("console", (m) => { if (["error", "warning"].includes(m.type())) msgs.push(m.type() + ": " + m.text().slice(0, 160)); });
    p.on("pageerror", (e) => msgs.push("pageerror: " + String(e).slice(0, 160)));
    // simulate Grammarly: extension attributes appear on <body> before React hydrates
    await p.evaluateOnNewDocument(() => { const t = setInterval(() => { if (document.body) { document.body.setAttribute("data-gr-ext-installed", ""); document.body.setAttribute("data-new-gr-c-s-check-loaded", "9.99.0"); clearInterval(t); } }, 0); });
    await p.goto(BASE + "/", { waitUntil: "networkidle0" });
    await p.evaluate(() => [...document.querySelectorAll("dt")].find((e) => e.textContent === "Files parsed").scrollIntoView({ block: "center" }));
    await new Promise((r) => setTimeout(r, 2500)); // counters have run
    // client-side navigation away, which unmounts the counters
    for (const href of ["/pricing", "/developers", "/benchmarks", "/"]) {
      await p.evaluate((h) => document.querySelector(`header a[href="${h}"], footer a[href="${h}"]`)?.click(), href);
      await new Promise((r) => setTimeout(r, 1200));
    }
    console.log("issues:", msgs.length ? "\n " + msgs.join("\n ") : "none");
  } finally {
    await b.close();
  }
  return msgs.length ? 1 : 0;
}

function isMainModule(entryArg = process.argv[1], moduleUrl = import.meta.url) {
  if (!entryArg) return false;
  try {
    return realpathSync(resolve(entryArg)) === realpathSync(fileURLToPath(moduleUrl));
  } catch {
    return pathToFileURL(resolve(entryArg)).href === moduleUrl;
  }
}

if (isMainModule()) {
  main()
    .then((code) => process.exit(code))
    .catch((error) => {
      console.error("E2E NAV FAILED:", error);
      process.exit(1);
    });
}

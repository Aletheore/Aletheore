// Regression check for two dev-mode issues: hydration warnings from browser extensions that edit <body> (Grammarly),
// and removeChild errors when counters or the pinned scene unmount during client-side navigation.
// Run against `npm run dev` (dev mode prints the warnings) with the server on :3100.
import puppeteer from "puppeteer-core";
import { realpathSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { chromeCandidates, findChromeExecutable } from "./chrome-lookup.mjs";

export { chromeCandidates, findChromeExecutable };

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
    for (const href of ["/changelog", "/developers", "/benchmarks", "/"]) {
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

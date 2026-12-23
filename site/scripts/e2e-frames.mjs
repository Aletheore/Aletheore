import puppeteer from "puppeteer-core";
import { existsSync, mkdirSync, realpathSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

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

const passes = [
  { name: "desktop", viewport: { width: 1440, height: 900 } },
  { name: "mobile", viewport: { width: 375, height: 812, isMobile: true } },
  { name: "wide", viewport: { width: 2560, height: 1300 } },
  { name: "zoom200", viewport: { width: 720, height: 450 } },
  { name: "reduced-motion", viewport: { width: 1440, height: 900 }, reduced: true },
  { name: "no-webgl", viewport: { width: 1440, height: 900 }, noWebGL: true },
];

async function initialScriptGzipBytes(baseUrl) {
  const html = await (await fetch(baseUrl)).text();
  // Next ships a legacy polyfill bundle marked noModule; modern browsers never download it, so it is not counted.
  const srcs = [...new Set([...html.matchAll(/<script([^>]+)>/g)].filter((m) => !/noModule/i.test(m[1])).map((m) => /src="([^"]+)"/.exec(m[1])?.[1]).filter(Boolean))];
  let total = 0;
  for (const s of srcs) total += gzipSync(Buffer.from(await (await fetch(new URL(s, baseUrl))).arrayBuffer())).length;
  return { total, count: srcs.length };
}

const slug = (r) => (r === "/" ? "home" : r.slice(1));

export async function main() {
  const BASE = process.env.BASE ?? "http://localhost:3100";
  const OUT = process.env.OUT ?? "e2e-out";
  mkdirSync(OUT, { recursive: true });

  const initial = await initialScriptGzipBytes(BASE);
  if (initial.total > 200 * 1024) {
    console.error(`initial JS ${initial.total} bytes gzipped exceeds the 200 KB budget`);
    process.exitCode = 1;
  }

  const executablePath = findChromeExecutable();
  const browser = await puppeteer.launch({
    executablePath,
    headless: "new",
    args: ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  const ROUTES = (process.env.ROUTES ?? "/,/pricing,/developers,/benchmarks,/dogfooding,/status,/privacy,/terms,/refund,/security").split(",");
  const results = [];
  let failed = false;
  let currentRoute = "/";
  const fail = (pass, msg) => { failed = true; results.push({ route: currentRoute, pass, fail: msg }); };

  try {
    for (const route of ROUTES) {
      for (const p of passes) {
        currentRoute = route;
        const page = await browser.newPage();
        try {
          await page.setViewport({ deviceScaleFactor: 1, ...p.viewport });
          const errors = [];
          page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
          page.on("pageerror", (e) => errors.push(String(e)));
          if (p.reduced) await page.emulateMediaFeatures([{ name: "prefers-reduced-motion", value: "reduce" }]);
          if (p.noWebGL) {
            await page.evaluateOnNewDocument(() => {
              const orig = HTMLCanvasElement.prototype.getContext;
              HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/i.test(t) ? null : orig.call(this, t, ...a); };
            });
          }
          await page.goto(BASE + route, { waitUntil: "networkidle0", timeout: 60000 });
          await new Promise((r) => setTimeout(r, 1200));

          const height = await page.evaluate(() => document.documentElement.scrollHeight);
          const seen = new Set();
          // The pinned scene advances once per 55% of viewport height. Sample more often than that so fast
          // scroll jumps cannot step over a state and report a false missing-step failure.
          const scrollHop = Math.round(p.viewport.height * 0.45);
          let i = 0;
          for (let y = 0; y < height; y += scrollHop, i++) {
            await page.evaluate((v) => window.scrollTo(0, v), y);
            await new Promise((r) => setTimeout(r, 350));
            const step = await page.evaluate(() => document.querySelector("[data-active-step]")?.getAttribute("data-active-step"));
            if (step !== null && step !== undefined) seen.add(step);
            if (i % 3 === 0) await page.screenshot({ path: `${OUT}/${slug(route)}-${p.name}-${String(i).padStart(2, "0")}.png` });
          }

          const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
          if (overflow > 0) fail(p.name, `horizontal overflow of ${overflow}px`);
          if (errors.length) fail(p.name, `console errors: ${errors.slice(0, 3).join(" | ")}`);
          const webgl = await page.evaluate(() => [...document.querySelectorAll("[data-webgl-ready]")].map((e) => e.getAttribute("data-webgl-ready")));
          if (route === "/" && (p.reduced || p.noWebGL) && webgl.includes("true")) fail(p.name, "WebGL started although it must be off in this pass");
          const pinned = p.viewport.width >= 768 && !p.reduced;
          if (route === "/" && p.name === "mobile" && (seen.size < 2 || !seen.has("0") || !seen.has("5"))) fail(p.name, `mobile scene did not progress from first to last step: ${[...seen].join(",")}`);
          if (route === "/" && pinned && p.name === "desktop" && seen.size < 6) fail(p.name, `pinned scene only reached steps ${[...seen].join(",")}`);
          results.push({ route, pass: p.name, height, overflow, steps: [...seen], webgl });
        } finally {
          await page.close();
        }
      }
    }
  } finally {
    await browser.close();
  }

  results.unshift({ initialJsGzipBytes: initial.total, scripts: initial.count, budget: 204800 });
  writeFileSync(`${OUT}/summary.json`, JSON.stringify(results, null, 2));
  console.log(JSON.stringify(results));
  process.exit(failed || process.exitCode ? 1 : 0);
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
  main().catch((error) => {
    console.error("E2E FRAMES FAILED:", error);
    process.exit(1);
  });
}

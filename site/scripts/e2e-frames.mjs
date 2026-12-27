import puppeteer from "puppeteer-core";
import { mkdirSync, realpathSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";
import { chromeCandidates, findChromeExecutable } from "./chrome-lookup.mjs";

export { chromeCandidates, findChromeExecutable };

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

const slug = (r) => (r === "/" ? "home" : r.slice(1).replaceAll("/", "-"));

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
  const ROUTES = (process.env.ROUTES ?? "/,/models/penteli,/cli,/research,/open-source,/developers,/benchmarks,/dogfooding,/status,/privacy,/terms,/refund,/security").split(",");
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
          // The test browser renders in software, which the scene rejects anyway: count attempts, not canvases.
          if (p.reduced) {
            await page.evaluateOnNewDocument(() => {
              const orig = HTMLCanvasElement.prototype.getContext;
              window.__webglAsked = 0;
              HTMLCanvasElement.prototype.getContext = function (t, ...a) { if (/webgl/i.test(t)) window.__webglAsked++; return orig.call(this, t, ...a); };
            });
          }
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
          // The Penteli story changes line as the page scrolls. Hop less than one viewport so no line is stepped over.
          const scrollHop = Math.round(p.viewport.height * 0.45);
          let i = 0;
          for (let y = 0; y < height; y += scrollHop, i++) {
            await page.evaluate((v) => window.scrollTo(0, v), y);
            await new Promise((r) => setTimeout(r, 350));
            const step = await page.evaluate(() => [...document.querySelectorAll(".lab-story__say")].findIndex((e) => e.dataset.now === "true"));
            if (step >= 0) seen.add(step);
            if (i % 3 === 0) await page.screenshot({ path: `${OUT}/${slug(route)}-${p.name}-${String(i).padStart(2, "0")}.png` });
          }

          const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
          if (overflow > 0) fail(p.name, `horizontal overflow of ${overflow}px`);
          if (errors.length) fail(p.name, `console errors: ${errors.slice(0, 3).join(" | ")}`);
          const paintings = await page.evaluate(() => document.querySelectorAll(".lab-art canvas").length);
          if ((p.reduced || p.noWebGL) && paintings) fail(p.name, "a live painting started although it must be off in this pass");
          if (route === "/models/penteli" && !p.reduced && seen.size < 3) fail(p.name, `the story only reached lines ${[...seen].join(",")}`);
          if (p.reduced && await page.evaluate(() => window.__webglAsked)) fail(p.name, "WebGL was asked for although motion is reduced");
          results.push({ route, pass: p.name, height, overflow, steps: [...seen], paintings });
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

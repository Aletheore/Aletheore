import { existsSync, readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { labs, penteli } from "@/content/labs";
import { BLOCKS, EXPERTS, isKept, KEPT_PER_BLOCK } from "@/data/penteli-experts";
import { groundHeight, isSoftwareName, routeToSummit, smooth } from "@/lib/painted-mountain";

const read = (p: string) => readFileSync(p, "utf8");
const copy = JSON.stringify({ labs, penteli });

afterEach(() => { vi.unstubAllEnvs(); vi.resetModules(); });

describe("Labs copy", () => {
  it("carries no em or en dashes", () => expect(copy).not.toMatch(/[–—]/));
  it("credits the model Penteli is built on, as its licence requires", () => {
    expect(Object.fromEntries(penteli.run.spec).Credits).toBe("Built on Swift-Qwen4-35B-A3B by UkisAI, Apache 2.0");
  });
  it("shows every compared model's full size next to its score, and says smaller copies exist", () => {
    for (const r of penteli.sizes.rows) { expect(r.gb).toBeGreaterThan(0); expect(r.score).not.toBe(""); }
    expect(penteli.sizes.note).toMatch(/full-precision/);
    expect(penteli.sizes.note).toMatch(/compressed copies/);
  });
  it("has the still pictures shown when motion is reduced or WebGL is missing", () => {
    for (const f of ["dawn", "day"]) expect(existsSync(`public/labs/${f}.jpg`)).toBe(true);
  });
});

describe("Penteli release switch", () => {
  const load = async (flag: string) => {
    vi.stubEnv("NEXT_PUBLIC_PENTELI_RELEASED", flag);
    vi.resetModules();
    const { labs } = await import("@/content/labs");
    const { footerColumns } = await import("@/data/site-links");
    return { repos: labs.repos.map((r) => r.href).filter(Boolean).join(" "), intro: labs.intro.body, footer: JSON.stringify(footerColumns) };
  };
  it("is off by default: no links to files that are not public yet", async () => {
    const page = await load("");
    expect(page.repos).not.toMatch(/penteli|huggingface/);
    expect(page.footer).not.toMatch(/huggingface/);
    expect(page.intro).toMatch(/in testing/);
    expect(read("src/app/models/penteli/page.tsx")).toMatch(/PENTELI_RELEASED \? <CopyPre/);
  });
  it("opens the links on release", async () => {
    const page = await load("1");
    expect(page.repos).toMatch(/Aletheore\/penteli/);
    expect(page.footer).toMatch(/huggingface\.co\/AletheoreLabs/);
    expect(page.intro).not.toMatch(/in testing/);
  });
});

describe("expert map", () => {
  it("keeps 160 of 256 experts in each of the 40 blocks, as the page says", () => {
    for (let b = 0; b < BLOCKS; b++) expect(Array.from({ length: EXPERTS }, (_, e) => isKept(b, e)).filter(Boolean)).toHaveLength(KEPT_PER_BLOCK);
    expect(BLOCKS * EXPERTS).toBe(10240);
  });
});

describe("painted mountain", () => {
  it("uses the same height formula in the shader and in the route", () => {
    const src = read("src/lib/painted-mountain.ts");
    // Constants that must appear once in the TypeScript height function and once in the GLSL one.
    for (const pair of [["(x - peak - 2.2) * 0.2 + 31.7", "(q-vec2(peak+2.2,0.))*.2+vec2(31.7,12.3)"], ["4.1 * Math.exp(-r / 2.5)", "4.1*exp(-R/2.5)"], ["(0.72 + 0.42 * s)", "(.72+.42*s)"], ["1.9 * Math.exp(", "1.9*exp("]]) {
      for (const text of pair) expect(src).toContain(text);
    }
  });
  it("leaves the still picture in place when the processor would have to draw", () => {
    for (const n of ["ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)), SwiftShader driver)", "llvmpipe (LLVM 17.0.6, 256 bits)", "Microsoft Basic Render Driver"]) expect(isSoftwareName(n)).toBe(true);
    for (const n of ["ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)", "ANGLE (Intel, Intel(R) UHD Graphics 620)", "Adreno (TM) 740", "Mali-G78"]) expect(isSoftwareName(n)).toBe(false);
  });
  it("starts under the sea and rises to a summit", () => {
    expect(groundHeight(3, 14, 0, 3)).toBeLessThan(0);
    expect(groundHeight(3, 14, 1, 3)).toBeGreaterThan(3);
    expect(smooth(0, 1, 0.5)).toBe(0.5);
  });
  it("draws the route upwards, ending far above where it starts", () => {
    const state = { up: 1, dawn: 0, day: 1, peak: 2.9, cut: 0, pan: 0, pitch: 0.2 };
    const path = routeToSummit(state, 1.7);
    const y = ([x, z]: [number, number]) => groundHeight(x, z, 1, state.peak);
    expect(path).toHaveLength(61);
    expect(path.flat().every(Number.isFinite)).toBe(true);
    expect(y(path[60])).toBeGreaterThan(y(path[0]) + 2);
  });
});

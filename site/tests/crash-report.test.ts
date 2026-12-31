import { describe, expect, it, vi } from "vitest";
import { buildEvent, endpoint, parseFrames, sendCrash, watchBrowserErrors } from "@/lib/crash-report";

const DSN = "https://abc123@o1.ingest.de.sentry.io/42";
const ctx = { side: "browser" as const, path: "/benchmarks?email=jane@example.com#x" };

function siteError(name = "TypeError", message = "x is undefined") {
  const error = new Error(message);
  error.name = name;
  error.stack = `${name}: ${message}\n    at go (https://www.aletheore.com/_next/static/chunks/a1.js?dpl=9:1:200)`;
  return error;
}

describe("crash reports", () => {
  it("hold no query, address or free text", () => {
    const text = JSON.stringify(buildEvent(siteError("Error", "bad question: my password is hunter2"), ctx));
    for (const leak of ["jane", "hunter2", "password", "dpl="]) expect(text).not.toContain(leak);
    expect(text).toContain('"transaction":"/benchmarks"');
    expect(text).toContain('"ip_address":"127.0.0.1"');
  });

  it("read Chrome and Safari stacks", () => {
    const want = [{ function: "go", filename: "/_next/static/a.js", lineno: 1, colno: 2 }];
    expect(parseFrames("Error\n    at go (https://a.com/_next/static/a.js:1:2)")).toEqual(want);
    expect(parseFrames("go@https://a.com/_next/static/a.js:1:2")).toEqual(want);
    expect(parseFrames("    at /Users/jane/site/route.js:3:4")[0].filename).toBe("route.js");
  });

  it("send nothing without a valid address, and never throw", async () => {
    const send = vi.fn(async () => new Response());
    expect(endpoint("")).toBeNull();
    expect(await sendCrash(siteError(), ctx, undefined, send)).toBe(false);
    expect(await sendCrash("text", ctx, DSN, send)).toBe(false);
    expect(send).not.toHaveBeenCalled();
    expect(await sendCrash(siteError(), ctx, DSN, send)).toBe(true);
    expect(await sendCrash(siteError(), ctx, DSN, () => Promise.reject(new Error("offline")))).toBe(false);
  });

  it("report the site's own errors once and ignore other scripts", () => {
    const target = new EventTarget();
    const report = vi.fn();
    watchBrowserErrors(target as unknown as Window, report);
    const fire = (error: unknown) => target.dispatchEvent(Object.assign(new Event("error"), { error }));
    const extension = siteError();
    extension.stack = "TypeError: x\n    at y (chrome-extension://abc/content.js:1:1)";
    fire(extension);
    fire(undefined);
    expect(report).not.toHaveBeenCalled();
    fire(siteError());
    fire(siteError());
    expect(report).toHaveBeenCalledTimes(1);
  });
});

import { describe, expect, it, vi } from "vitest";
import {
  buildChromeLaunchOptions,
  DEFAULT_LAUNCH_TIMEOUT_MS,
  launchBrowserWithRetry,
} from "../scripts/companion-browser.mjs";

describe("companion Chrome launch options", () => {
  it("raises the launch timeout above 30s and disables GPU on Windows CI", () => {
    const winCi = buildChromeLaunchOptions({
      executablePath: "C:\\Chrome\\chrome.exe",
      ci: true,
      platform: "win32",
    });
    expect(winCi.timeout).toBe(DEFAULT_LAUNCH_TIMEOUT_MS);
    expect(winCi.timeout).toBeGreaterThan(30_000);
    expect(winCi.args).toEqual(["--no-sandbox", "--disable-gpu"]);

    const linuxCi = buildChromeLaunchOptions({
      executablePath: "/usr/bin/google-chrome",
      ci: true,
      platform: "linux",
    });
    expect(linuxCi.args).toEqual(["--no-sandbox"]);

    const local = buildChromeLaunchOptions({
      executablePath: "/usr/bin/google-chrome",
      ci: false,
      platform: "win32",
    });
    expect(local.args).toEqual([]);
  });

  it("retries once on Windows when the first launch times out", async () => {
    const fakeBrowser = { close: vi.fn() };
    const launch = vi
      .fn()
      .mockRejectedValueOnce(new Error("Timed out after 30000 ms while waiting for the WS endpoint URL to appear in stdout!"))
      .mockResolvedValueOnce(fakeBrowser);
    const onRetry = vi.fn();

    const browser = await launchBrowserWithRetry(launch, {
      executablePath: "C:\\Chrome\\chrome.exe",
      ci: true,
      platform: "win32",
      retryDelayMs: 0,
      onRetry,
    });

    expect(browser).toBe(fakeBrowser);
    expect(launch).toHaveBeenCalledTimes(2);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("rethrows when launch fails on every allowed attempt", async () => {
    const launch = vi.fn().mockRejectedValue(new Error("still timed out"));

    await expect(
      launchBrowserWithRetry(launch, {
        executablePath: "C:\\Chrome\\chrome.exe",
        ci: true,
        platform: "win32",
        retryDelayMs: 0,
      }),
    ).rejects.toThrow("still timed out");
    expect(launch).toHaveBeenCalledTimes(2);
  });
});

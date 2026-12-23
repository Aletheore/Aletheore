export const DEFAULT_LAUNCH_TIMEOUT_MS = 60_000;

/**
 * Builds Puppeteer launch options for headless Chrome in companion E2E runs.
 * Raises the launch timeout above Puppeteer's 30 s default and disables GPU
 * compositing on Windows CI runners where cold Chrome launches can stall.
 */
export function buildChromeLaunchOptions({
  executablePath,
  ci = Boolean(process.env.CI),
  platform = process.platform,
  timeout = DEFAULT_LAUNCH_TIMEOUT_MS,
}) {
  const args = [];
  if (ci) {
    args.push("--no-sandbox");
    if (platform === "win32") {
      args.push("--disable-gpu");
    }
  }
  return {
    executablePath,
    headless: true,
    timeout,
    args,
  };
}

/**
 * Launches Chrome with one retry on transient launch failures/timeouts.
 */
export async function launchBrowserWithRetry(
  launch,
  {
    executablePath,
    ci = Boolean(process.env.CI),
    platform = process.platform,
    timeout = DEFAULT_LAUNCH_TIMEOUT_MS,
    maxAttempts = platform === "win32" ? 2 : 1,
    retryDelayMs = 1_000,
    onRetry,
  },
) {
  const options = buildChromeLaunchOptions({ executablePath, ci, platform, timeout });
  let lastError;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      return await launch(options);
    } catch (error) {
      lastError = error;
      if (attempt === maxAttempts) {
        throw error;
      }
      if (onRetry) {
        onRetry(attempt, error);
      }
      if (retryDelayMs > 0) {
        await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
      }
    }
  }
  throw lastError;
}

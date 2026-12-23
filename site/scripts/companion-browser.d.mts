export const DEFAULT_LAUNCH_TIMEOUT_MS: number;

export interface ChromeLaunchConfig {
  executablePath: string;
  ci?: boolean;
  platform?: NodeJS.Platform;
  timeout?: number;
}

export interface ChromeLaunchOptions {
  executablePath: string;
  headless: true;
  timeout: number;
  args: string[];
}

export interface RetryLaunchConfig extends ChromeLaunchConfig {
  maxAttempts?: number;
  retryDelayMs?: number;
  onRetry?: (attempt: number, error: unknown) => void;
}

export function buildChromeLaunchOptions(config: ChromeLaunchConfig): ChromeLaunchOptions;

export function launchBrowserWithRetry<T>(
  launch: (options: ChromeLaunchOptions) => Promise<T>,
  config: RetryLaunchConfig,
): Promise<T>;

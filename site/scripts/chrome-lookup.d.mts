export function chromeCandidates(
  env?: Record<string, string | undefined>,
  platform?: string,
): string[];

export function findChromeExecutable(options?: {
  env?: Record<string, string | undefined>;
  platform?: string;
  pathExists?: (candidate: string) => boolean;
}): string;

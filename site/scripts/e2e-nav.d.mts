export function chromeCandidates(env?: Record<string, string | undefined>, platform?: NodeJS.Platform): string[];

export function findChromeExecutable(options?: {
  env?: Record<string, string | undefined>;
  platform?: NodeJS.Platform;
  pathExists?: (path: string) => boolean;
}): string;

export function main(): Promise<number>;

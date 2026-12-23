/**
 * Crash reports for the extension: the error type, where in this extension's
 * code it happened, and versions. Never a file path, a symbol or any workspace
 * content.
 *
 * Written by hand instead of using Sentry's SDK: the SDK listens for errors in
 * the whole process, and every installed extension shares one process, so it
 * would report other extensions' errors too.
 */
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { randomUUID } from 'node:crypto';

/** The public client key of the CLI's own project; it can only send reports. */
const KEY = '2db08ff31f604202c9bccb356383f072';
const ENDPOINT = 'https://o4512209917444096.ingest.de.sentry.io/api/4512209960173648/envelope/';
const MAX_REPORTS_PER_SESSION = 5;
const OFF = new Set(['0', 'false', 'no', 'off']);
/** Messages the JavaScript engine words itself. Any other message may quote a path or file contents. */
const ENGINE_WORDED = new Set(['TypeError', 'ReferenceError', 'RangeError']);

export interface Consent {
  /** VS Code's own telemetry switch. */
  telemetryEnabled: boolean;
  /** The `aletheore.crashReporting` setting. */
  setting: boolean;
  /** `ALETHEORE_CRASH_REPORTING`, which the CLI also obeys. */
  env: string | undefined;
  /** What `aletheore config crash-reporting off` saved, if anything. */
  cliPreference: boolean | undefined;
}

/** Every switch must allow it: turning reports off in any one place turns them off here. */
export function allowed(consent: Consent): boolean {
  return (
    consent.telemetryEnabled &&
    consent.setting &&
    !(consent.env !== undefined && OFF.has(consent.env.trim().toLowerCase())) &&
    consent.cliPreference !== false
  );
}

export function readCliPreference(home: string = os.homedir()): boolean | undefined {
  try {
    const file = path.join(home, '.config', 'aletheore', 'preferences.json');
    const value = (JSON.parse(fs.readFileSync(file, 'utf8')) as { crash_reporting?: unknown }).crash_reporting;
    return typeof value === 'boolean' ? value : undefined;
  } catch {
    return undefined;
  }
}

export interface Frame {
  function: string;
  filename: string;
  lineno: number;
  colno: number;
}

/** Stack frames, oldest first as Sentry wants them, with only the file's own name. */
export function parseFrames(stack: string | undefined): Frame[] {
  const frames: Frame[] = [];
  for (const line of (stack ?? '').split('\n')) {
    const match = /^\s*at (?:(.+?) \()?(.+?):(\d+):(\d+)\)?$/.exec(line);
    if (match) {
      frames.push({
        function: match[1] ?? '?',
        filename: match[2].split(/[\\/]/).pop() ?? '?',
        lineno: Number(match[3]),
        colno: Number(match[4]),
      });
    }
  }
  return frames.reverse();
}

export interface Versions {
  extension: string;
  vscode: string;
}

export function buildEvent(error: Error, versions: Versions): Record<string, unknown> {
  const type = error.constructor?.name || 'Error';
  return {
    event_id: randomUUID().replace(/-/g, ''),
    timestamp: Date.now() / 1000,
    platform: 'node',
    level: 'error',
    environment: 'production',
    release: `aletheore-vscode@${versions.extension}`,
    tags: { component: 'vscode', vscode: versions.vscode },
    contexts: { os: { name: process.platform }, runtime: { name: 'node', version: process.version } },
    sdk: { name: 'aletheore.vscode', version: versions.extension },
    // Without an address of its own, Sentry looks up a city from the sender's. This one has no location.
    user: { ip_address: '127.0.0.1' },
    exception: {
      values: [
        {
          type,
          value: ENGINE_WORDED.has(type) ? error.message.slice(0, 300) : '(text withheld)',
          stacktrace: { frames: parseFrames(error.stack) },
        },
      ],
    },
  };
}

const sent = new Set<string>();

/** Report one unexpected error. Never throws, and sends each distinct error once per session. */
export async function reportCrash(
  error: unknown,
  versions: Versions,
  consent: Consent,
  send: (url: string, init: RequestInit) => Promise<unknown> = fetch,
): Promise<boolean> {
  try {
    // An error with a code (ENOENT, EACCES, ECONNRESET) is this machine's disk or network, not a bug here.
    if (!(error instanceof Error) || 'code' in error || !allowed(consent)) {
      return false;
    }
    const last = parseFrames(error.stack).pop();
    const signature = `${error.constructor?.name}:${last?.function}:${last?.lineno}:${last?.colno}`;
    if (sent.has(signature) || sent.size >= MAX_REPORTS_PER_SESSION) {
      return false;
    }
    sent.add(signature);
    const event = buildEvent(error, versions);
    const body = [{ event_id: event.event_id, sent_at: new Date().toISOString() }, { type: 'event' }, event]
      .map((part) => JSON.stringify(part))
      .join('\n');
    await send(ENDPOINT, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-sentry-envelope',
        'X-Sentry-Auth': `Sentry sentry_version=7, sentry_client=aletheore-vscode/${versions.extension}, sentry_key=${KEY}`,
      },
      body,
      signal: AbortSignal.timeout(5000),
    });
    return true;
  } catch {
    return false;
  }
}

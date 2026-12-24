/**
 * Runs Aletheore's CLI for the one feature that has no MCP equivalent
 * (`tests-for --json`) and locates the executable.
 *
 * The issue asks the extension to work when the CLI is missing: every failure
 * here is turned into a typed error with a message the extension can show,
 * never a raw stack trace.
 */
import { ChildProcess, spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import * as path from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { AletheoreNotFoundError } from './mcp';
import { UNTRUSTED_WORKSPACE_MESSAGE } from './model';

export interface Executable {
  command: string;
  args: string[];
}

/** Raised when the CLI exists but exits non-zero. */
export class AletheoreCliError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AletheoreCliError';
  }
}

/**
 * Raised when something would have run on behalf of a workspace the user has
 * not trusted. Both candidates would be code from that workspace: the
 * configured binary and the checkout's own `.venv`.
 */
export class UntrustedWorkspaceError extends Error {
  constructor() {
    super(UNTRUSTED_WORKSPACE_MESSAGE);
    this.name = 'UntrustedWorkspaceError';
  }
}

export interface ResolveOptions {
  /**
   * False for a workspace the user has not trusted. The rule is applied before
   * any path is looked at, so neither the configured binary nor the workspace
   * `.venv` is resolved — let alone spawned.
   */
  trusted?: boolean;
}

/**
 * Resolution order: the configured path, the workspace virtualenv, then PATH.
 * A repository checkout that ran `pip install -e .` has `.venv/bin/aletheore`,
 * which is the common case for someone already using Aletheore from a terminal.
 *
 * In a workspace the user has not trusted, nothing is resolved at all: a
 * cloned repository controls both `.vscode/settings.json` and its own `.venv`.
 */
export function resolveExecutable(repoPath: string, configured?: string, options: ResolveOptions = {}): Executable {
  if (options.trusted === false) {
    throw new UntrustedWorkspaceError();
  }
  const explicit = (configured || '').trim();
  if (explicit) {
    return { command: explicit, args: [] };
  }
  const venv = process.platform === 'win32'
    ? path.join(repoPath, '.venv', 'Scripts', 'aletheore.exe')
    : path.join(repoPath, '.venv', 'bin', 'aletheore');
  if (existsSync(venv)) {
    return { command: venv, args: [] };
  }
  return { command: 'aletheore', args: [] };
}

export interface RunOptions {
  cwd: string;
  timeoutMs?: number;
}

/** Runs the CLI and parses stdout as JSON. */
export function runJson<T>(executable: Executable, args: string[], options: RunOptions): Promise<T> {
  const timeoutMs = options.timeoutMs ?? 120_000;
  return new Promise<T>((resolve, reject) => {
    const child = spawnTree(executable, args, options.cwd);
    let stdout = '';
    let stderr = '';
    const stdoutDecoder = new StringDecoder('utf8');
    const stderrDecoder = new StringDecoder('utf8');
    const timer = setTimeout(() => {
      // Reject once the stop has been sent (POSIX) or taskkill has finished
      // (Windows), so the caller does not move on while the tree still runs.
      void killTree(child).finally(() =>
        reject(new AletheoreCliError(`aletheore ${args[0]} timed out after ${timeoutMs} ms`)),
      );
    }, timeoutMs);

    child.stdout.on('data', (chunk: Buffer) => {
      stdout += stdoutDecoder.write(chunk);
    });
    child.stderr.on('data', (chunk: Buffer) => {
      stderr += stderrDecoder.write(chunk);
    });
    child.on('error', (error: NodeJS.ErrnoException) => {
      clearTimeout(timer);
      if (error.code === 'ENOENT') {
        reject(new AletheoreNotFoundError(`aletheore was not found at ${executable.command}`));
        return;
      }
      reject(new AletheoreCliError(`could not start aletheore: ${error.message}`));
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      stdout += stdoutDecoder.end();
      stderr += stderrDecoder.end();
      if (code !== 0) {
        if (/no such command\b/i.test(stderr)) {
          reject(
            new AletheoreCliError(
              `aletheore does not have the \`${args[0]}\` command — update Aletheore (pip install -U aletheore).`,
            ),
          );
          return;
        }
        const detail = firstLine(stderr) || `exit code ${code}`;
        reject(new AletheoreCliError(detail));
        return;
      }
      try {
        resolve(JSON.parse(stdout) as T);
      } catch {
        reject(
          new AletheoreCliError(
            `aletheore ${args[0]} printed something that is not JSON — update Aletheore `
              + `(this needs a version with \`${args[0]} --json\`).`,
          ),
        );
      }
    });
  });
}

/** Runs the CLI and returns its stdout as text (scan, or any non-JSON command). */
export function runText(executable: Executable, args: string[], options: RunOptions): Promise<string> {
  const timeoutMs = options.timeoutMs ?? 600_000;
  return new Promise<string>((resolve, reject) => {
    const child = spawnTree(executable, args, options.cwd);
    let stdout = '';
    let stderr = '';
    const stdoutDecoder = new StringDecoder('utf8');
    const stderrDecoder = new StringDecoder('utf8');
    const timer = setTimeout(() => {
      // Reject once the stop has been sent (POSIX) or taskkill has finished
      // (Windows), so the caller does not move on while the tree still runs.
      void killTree(child).finally(() =>
        reject(new AletheoreCliError(`aletheore ${args[0]} timed out after ${timeoutMs} ms`)),
      );
    }, timeoutMs);
    child.stdout.on('data', (chunk: Buffer) => {
      stdout += stdoutDecoder.write(chunk);
    });
    child.stderr.on('data', (chunk: Buffer) => {
      stderr += stderrDecoder.write(chunk);
    });
    child.on('error', (error: NodeJS.ErrnoException) => {
      clearTimeout(timer);
      if (error.code === 'ENOENT') {
        reject(new AletheoreNotFoundError(`aletheore was not found at ${executable.command}`));
        return;
      }
      reject(new AletheoreCliError(`could not start aletheore: ${error.message}`));
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      stdout += stdoutDecoder.end();
      stderr += stderrDecoder.end();
      if (code !== 0) {
        reject(new AletheoreCliError(firstLine(stderr) || `exit code ${code}`));
        return;
      }
      resolve(stdout);
    });
  });
}

/**
 * Spawns the CLI as the leader of its own process group on POSIX, so a timeout
 * can stop the scanners it started (semgrep, bandit, ...) along with it.
 */
function spawnTree(executable: Executable, args: string[], cwd: string): ChildProcess & {
  stdout: NodeJS.ReadableStream;
  stderr: NodeJS.ReadableStream;
} {
  return spawn(executable.command, [...executable.args, ...args], {
    cwd,
    stdio: ['ignore', 'pipe', 'pipe'],
    detached: process.platform !== 'win32',
    windowsHide: true,
  }) as ChildProcess & { stdout: NodeJS.ReadableStream; stderr: NodeJS.ReadableStream };
}

/** Grace period between SIGTERM and SIGKILL for a timed-out CLI. */
const KILL_GRACE_MS = 5_000;

/**
 * Stops the CLI and every process it started.
 *
 * POSIX: SIGTERM to the whole process group, then SIGKILL to the group after
 * the grace period. The escalation is not cancelled when the CLI itself exits:
 * a scanner it started may ignore SIGTERM and outlive it, and a group that is
 * already gone just answers ESRCH. Any other failure to signal the group
 * (EPERM) falls back to signalling the CLI process directly.
 *
 * Windows: `taskkill /T /F` walks the tree; the promise settles when taskkill
 * has exited, and a failed taskkill falls back to `child.kill()`.
 */
export function killTree(child: ChildProcess, graceMs: number = KILL_GRACE_MS): Promise<void> {
  const pid = child.pid;
  if (!pid || pid <= 0) {
    return Promise.resolve();
  }
  if (process.platform === 'win32') {
    return new Promise<void>((resolve) => {
      const killer = spawn('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true });
      killer.on('error', () => {
        child.kill();
        resolve();
      });
      killer.on('exit', (code) => {
        if (code !== 0) {
          child.kill();
        }
        resolve();
      });
    });
  }
  const signalGroup = (signal: NodeJS.Signals): boolean => {
    try {
      process.kill(-pid, signal);
      return true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ESRCH') {
        return false; // the whole group is already gone
      }
      child.kill(signal);
      return true;
    }
  };
  if (signalGroup('SIGTERM')) {
    const escalate = setTimeout(() => signalGroup('SIGKILL'), graceMs);
    escalate.unref();
  }
  return Promise.resolve();
}

function firstLine(text: string): string {
  return text.split('\n').map((line) => line.trim()).find((line) => line.length > 0) || '';
}

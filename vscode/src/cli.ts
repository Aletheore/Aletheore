/**
 * Runs Aletheore's CLI for the one feature that has no MCP equivalent
 * (`tests-for --json`) and locates the executable.
 *
 * The issue asks the extension to work when the CLI is missing: every failure
 * here is turned into a typed error with a message the extension can show,
 * never a raw stack trace.
 */
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import * as path from 'node:path';
import { AletheoreNotFoundError } from './mcp';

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
 * Resolution order: the configured path, the workspace virtualenv, then PATH.
 * A repository checkout that ran `pip install -e .` has `.venv/bin/aletheore`,
 * which is the common case for someone already using Aletheore from a terminal.
 */
export function resolveExecutable(repoPath: string, configured?: string): Executable {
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
    const child = spawn(executable.command, [...executable.args, ...args], {
      cwd: options.cwd,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(new AletheoreCliError(`aletheore ${args[0]} timed out after ${timeoutMs} ms`));
    }, timeoutMs);

    child.stdout.on('data', (chunk: Buffer) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk: Buffer) => {
      stderr += chunk.toString('utf8');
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
      if (code !== 0) {
        const detail = firstLine(stderr) || `exit code ${code}`;
        reject(new AletheoreCliError(detail));
        return;
      }
      try {
        resolve(JSON.parse(stdout) as T);
      } catch {
        reject(new AletheoreCliError('aletheore printed something that is not JSON'));
      }
    });
  });
}

/** Runs the CLI and returns its stdout as text (scan, or any non-JSON command). */
export function runText(executable: Executable, args: string[], options: RunOptions): Promise<string> {
  const timeoutMs = options.timeoutMs ?? 600_000;
  return new Promise<string>((resolve, reject) => {
    const child = spawn(executable.command, [...executable.args, ...args], {
      cwd: options.cwd,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(new AletheoreCliError(`aletheore ${args[0]} timed out after ${timeoutMs} ms`));
    }, timeoutMs);
    child.stdout.on('data', (chunk: Buffer) => {
      stdout += chunk.toString('utf8');
    });
    child.stderr.on('data', (chunk: Buffer) => {
      stderr += chunk.toString('utf8');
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
      if (code !== 0) {
        reject(new AletheoreCliError(firstLine(stderr) || `exit code ${code}`));
        return;
      }
      resolve(stdout);
    });
  });
}

function firstLine(text: string): string {
  return text.split('\n').map((line) => line.trim()).find((line) => line.length > 0) || '';
}

/**
 * A timed-out CLI must not leave scanners behind. The test builds the case the
 * stop has to survive: the CLI exits on SIGTERM, but a process it started
 * ignores SIGTERM and would outlive it without the SIGKILL to the group.
 */
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import {
  AletheoreCliError,
  killTree,
  resolveExecutable,
  runJson,
  runText,
  UntrustedWorkspaceError,
} from '../src/cli';

/**
 * Running and not a zombie. Once its parent has exited, a killed grandchild
 * waits to be reaped by init; in a container whose init does not reap, it stays
 * a zombie (state Z) and `kill(pid, 0)` would still report it alive.
 */
function alive(pid: number): boolean {
  try {
    const state = execFileSync('ps', ['-o', 'stat=', '-p', String(pid)], { encoding: 'utf8' }).trim();
    return state.length > 0 && !state.startsWith('Z');
  } catch {
    return false; // ps exits non-zero when the pid is gone
  }
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

test('killTree stops a grandchild that ignores SIGTERM after the CLI has exited', { skip: process.platform === 'win32' }, async () => {
  // The grandchild ignores SIGTERM and prints its pid; the leader exits on
  // SIGTERM (the default) as soon as it has relayed that pid.
  const grandchild = "process.on('SIGTERM', () => {}); console.log(process.pid); setInterval(() => {}, 1000);";
  const leader = `
    const { spawn } = require('node:child_process');
    const child = spawn(process.execPath, ['-e', ${JSON.stringify(grandchild)}], { stdio: ['ignore', 'pipe', 'ignore'] });
    child.stdout.on('data', (chunk) => process.stdout.write(chunk));
    setInterval(() => {}, 1000);
  `;
  const cli = spawn(process.execPath, ['-e', leader], { stdio: ['ignore', 'pipe', 'ignore'], detached: true });
  const grandchildPid = await new Promise<number>((resolve, reject) => {
    cli.stdout.once('data', (chunk: Buffer) => resolve(Number(chunk.toString().trim())));
    cli.once('error', reject);
  });
  assert.ok(alive(grandchildPid), 'grandchild should be running before the stop');

  const leaderExited = new Promise<void>((resolve) => cli.once('exit', () => resolve()));
  await killTree(cli, 200);
  await leaderExited;
  await sleep(100);
  assert.ok(alive(grandchildPid), 'the grandchild ignores SIGTERM, so it is still running within the grace period');

  await sleep(400);
  assert.equal(alive(grandchildPid), false, 'SIGKILL to the group stops it after the leader has exited');
});

test('killTree on a process that already exited resolves without throwing', { skip: process.platform === 'win32' }, async () => {
  const cli = spawn(process.execPath, ['-e', ''], { stdio: 'ignore', detached: true });
  await new Promise<void>((resolve) => cli.once('exit', () => resolve()));
  await killTree(cli, 50);
});

async function waitForExit(pid: number, timeoutMs = 2_000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      process.kill(pid, 0);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ESRCH') {
        return true;
      }
    }
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  return false;
}

test('killTree terminates child and grandchild processes on win32', { skip: process.platform !== 'win32' }, async () => {
  const script =
    'const { spawn } = require("node:child_process");'
    + 'const grand = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], { stdio: "ignore", windowsHide: true });'
    + 'console.log(grand.pid);'
    + 'setInterval(() => {}, 1000);';
  const cli = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true });
  let grandchildPid: number | undefined;
  try {
    const line = await new Promise<string>((resolve, reject) => {
      let buf = '';
      const onData = (chunk: string) => {
        buf += chunk;
        const nl = buf.indexOf('\n');
        if (nl !== -1) {
          cleanup();
          resolve(buf.slice(0, nl).trim());
        }
      };
      const onError = (err: Error) => {
        cleanup();
        reject(err);
      };
      const onExit = (code: number | null) => {
        cleanup();
        reject(new Error(`child exited early (${code})`));
      };
      const cleanup = () => {
        cli.stdout.off('data', onData);
        cli.off('error', onError);
        cli.off('exit', onExit);
      };
      cli.stdout.setEncoding('utf8');
      cli.stdout.on('data', onData);
      cli.once('error', onError);
      cli.once('exit', onExit);
    });
    grandchildPid = Number(line);
    assert.ok(Number.isInteger(grandchildPid) && grandchildPid > 0);
    assert.doesNotThrow(() => process.kill(grandchildPid!, 0));

    await killTree(cli, 50);

    assert.equal(await waitForExit(cli.pid!), true, 'expected child process to exit');
    assert.equal(await waitForExit(grandchildPid), true, 'expected grandchild process to exit');
  } finally {
    if (grandchildPid !== undefined) {
      try {
        process.kill(grandchildPid, 'SIGKILL');
      } catch {
        // already exited
      }
    }
    try {
      cli.kill('SIGKILL');
    } catch {
      // already exited
    }
  }
});

test('killTree on a process that already exited resolves without throwing (win32)', { skip: process.platform !== 'win32' }, async () => {
  const cli = spawn(process.execPath, ['-e', ''], { stdio: 'ignore', windowsHide: true });
  await new Promise<void>((resolve) => cli.once('exit', () => resolve()));
  await killTree(cli, 50);
});

/** A checkout that ran `pip install -e .`: the CLI lives inside the repository. */
function venvPath(repo: string): string {
  return process.platform === 'win32'
    ? path.join(repo, '.venv', 'Scripts', 'aletheore.exe')
    : path.join(repo, '.venv', 'bin', 'aletheore');
}

function tempRepo(t: { after: (fn: () => void) => void }): string {
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), 'aletheore-resolve-'));
  t.after(() => fs.rmSync(repo, { recursive: true, force: true }));
  return repo;
}

function repoWithVenv(t: { after: (fn: () => void) => void }): string {
  const repo = tempRepo(t);
  fs.mkdirSync(path.dirname(venvPath(repo)), { recursive: true });
  fs.writeFileSync(venvPath(repo), '');
  return repo;
}

test('resolveExecutable falls back to PATH when the checkout has no .venv', (t) => {
  assert.deepEqual(resolveExecutable(tempRepo(t)), { command: 'aletheore', args: [] });
});

test('resolveExecutable prefers the workspace .venv over PATH, and an explicit path over both', (t) => {
  const repo = repoWithVenv(t);
  assert.deepEqual(resolveExecutable(repo), { command: venvPath(repo), args: [] });
  assert.deepEqual(resolveExecutable(repo, ' /opt/aletheore '), { command: '/opt/aletheore', args: [] });
});

/**
 * A CLI from before `--json` (pre-0.18.0) answers in prose. The extension cannot
 * parse that, and the useful thing to say is to update Aletheore, not that a
 * parse failed.
 */
test('a CLI that prints prose for --json is told to update, naming the flag', async (t) => {
  const repo = tempRepo(t);
  const cli = { command: process.execPath, args: ['-e', "console.log('Tests for a.py: none')"] };
  await assert.rejects(
    runJson<unknown>(cli, ['tests-for', 'a.py', '--json'], { cwd: repo }),
    (error: unknown) =>
      error instanceof AletheoreCliError
      && /not JSON/.test(error.message)
      && /update aletheore/i.test(error.message)
      && /tests-for --json/.test(error.message),
  );
});

test('a CLI missing a subcommand is told to update, naming the command', async (t) => {
  const repo = tempRepo(t);
  const cli = {
    command: process.execPath,
    args: ['-e', "console.error('Usage: aletheore [OPTIONS] COMMAND\\nError: No such command \\x27facts\\x27.'); process.exit(2);"],
  };
  await assert.rejects(
    runJson<unknown>(cli, ['facts', 'a.py', '--json'], { cwd: repo }),
    (error: unknown) =>
      error instanceof AletheoreCliError
      && /does not have the `facts` command/.test(error.message)
      && /update aletheore/i.test(error.message),
  );
});

/**
 * The rule this PR is about: a cloned repository controls both its settings and
 * its `.venv`, so in a workspace the user has not trusted nothing is resolved —
 * not the configured binary, not the `.venv` it actually ships.
 */
test('resolveExecutable resolves nothing in a workspace the user has not trusted', (t) => {
  const repo = repoWithVenv(t);
  assert.throws(() => resolveExecutable(repo, '', { trusted: false }), UntrustedWorkspaceError);
  assert.throws(() => resolveExecutable(repo, '/opt/aletheore', { trusted: false }), UntrustedWorkspaceError);
});

test('runJson and runText preserve multi-byte UTF-8 characters split across chunks', async (t) => {
  const repo = tempRepo(t);
  const jsonCli = {
    command: process.execPath,
    args: [
      '-e',
      "process.stdout.write(Buffer.from([0x7b, 0x22, 0x76, 0x22, 0x3a, 0x22, 0xf0, 0x9f]));"
        + "setTimeout(() => process.stdout.write(Buffer.from([0x9a, 0x80, 0x22, 0x7d])), 25);",
    ],
  };
  const parsed = await runJson<{ v: string }>(jsonCli, ['scan'], { cwd: repo });
  assert.deepEqual(parsed, { v: '🚀' });

  const textCli = {
    command: process.execPath,
    args: [
      '-e',
      "process.stdout.write(Buffer.from([0x63, 0x61, 0x66, 0xc3]));"
        + "setTimeout(() => process.stdout.write(Buffer.from([0xa9])), 25);",
    ],
  };
  const text = await runText(textCli, ['scan'], { cwd: repo });
  assert.equal(text, 'café');
});

test('killTree ignores non-positive child pids safely', async () => {
  await killTree({ pid: 0, kill: () => { throw new Error('should not kill'); } } as unknown as ReturnType<typeof spawn>);
  await killTree({ pid: -5, kill: () => { throw new Error('should not kill'); } } as unknown as ReturnType<typeof spawn>);
});

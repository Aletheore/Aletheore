/**
 * The ways the harness could write a file that reads like a measurement while
 * nothing was measured: a missing `--runs`, a zero, a NaN, a value the next
 * flag swallowed, or a misspelt flag that left the default in place. Each case
 * throws before VS Code is launched.
 *
 *   node --test benchmarks/vscode-extension/host/run.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { lstatSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs, prepareExtension } from './run.mjs';

test('the defaults measure one run against stable', () => {
  const args = parseArgs([]);
  assert.equal(args.runs, 1);
  assert.equal(args.vscodeVersion, 'stable');
});

test('--runs is read as a number, and kebab-case flags land on camelCase keys', () => {
  const args = parseArgs(['--runs', '5', '--out', 'out.json', '--vscode-version', '1.150.0']);
  assert.equal(args.runs, 5);
  assert.equal(args.out, 'out.json');
  assert.equal(args.vscodeVersion, '1.150.0');
});

test('a run count that would measure nothing is refused', () => {
  for (const value of ['0', '-2', 'abc', '1.5']) {
    assert.throws(
      () => parseArgs(['--runs', value]),
      /--runs must be a whole number of at least 1/,
      `--runs ${value} was accepted`,
    );
  }
});

test('a flag with no value is refused instead of swallowing the next flag', () => {
  assert.throws(() => parseArgs(['--out']), /--out needs a value/);
  assert.throws(() => parseArgs(['--runs', '--out', 'x.json']), /--runs needs a value/);
  assert.throws(() => parseArgs(['--out', '']), /--out needs a value/);
});

test('every flag the harness reads is accepted', () => {
  const args = parseArgs(['--vscode-executable-path', '/opt/code/code']);
  assert.equal(args.vscodeExecutablePath, '/opt/code/code');
});

test('an unknown flag is refused instead of leaving the default in place', () => {
  // `--run 5` used to be stored under `run`, so `runs` stayed 1.
  for (const flag of ['--run', '--vscode', '--Runs', 'runs']) {
    assert.throws(
      () => parseArgs([flag, '5']),
      (error) => error.name === 'UsageError' && error.message.startsWith(`unknown flag ${flag};`),
      `${flag} was accepted`,
    );
  }
});

test('an unknown flag written as --flag=value is reported as unknown', () => {
  // The hint for the `=` form, `--run 5`, would name a flag that does not exist either.
  for (const argv of [['--run=5'], ['--run=5', 'x'], ['runs=5']]) {
    assert.throws(
      () => parseArgs(argv),
      (error) => error.name === 'UsageError' && error.message.startsWith(`unknown flag ${argv[0]};`),
      `${argv.join(' ')} was not reported as an unknown flag`,
    );
  }
});

test('--flag=value is refused, whatever follows it', () => {
  // Followed by a bare word, `--runs=5` used to be stored under `runs=5`.
  for (const argv of [['--runs=5'], ['--runs=5', 'x'], ['--runs=5', '--out', 'x.json']]) {
    assert.throws(
      () => parseArgs(argv),
      (error) => error.name === 'UsageError' && /^--runs=5: pass the value as the next argument/.test(error.message),
      `${argv.join(' ')} was accepted`,
    );
  }
});

test('a bad command line exits 2 before VS Code is launched', () => {
  const harness = fileURLToPath(new URL('./run.mjs', import.meta.url));
  for (const argv of [['--run', '5'], ['--runs=5', 'x']]) {
    const run = spawnSync(process.execPath, [harness, ...argv], { encoding: 'utf8' });
    assert.equal(run.status, 2, `${argv.join(' ')} exited ${run.status}: ${run.stderr}`);
    assert.match(run.stderr, /UsageError/);
    assert.doesNotMatch(run.stdout, /host run/);
  }
});

test('prepareExtension strips activationEvents and links out/ without elevation', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'host-ext-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const target = prepareExtension(join(dir, 'extension'));
  const manifest = JSON.parse(readFileSync(join(target, 'package.json'), 'utf8'));
  assert.deepEqual(manifest.activationEvents, []);
  assert.equal(manifest.main, './out/extension.js');

  const linkedOut = join(target, 'out');
  assert.equal(lstatSync(linkedOut).isSymbolicLink(), true);
  const expectedOut = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..', '..', 'vscode', 'out');
  assert.equal(realpathSync(linkedOut), realpathSync(expectedOut));
});

test('host/run.mjs still runs when invoked through a symlinked path', (t) => {
  const script = fileURLToPath(new URL('./run.mjs', import.meta.url));
  const dir = mkdtempSync(join(tmpdir(), 'host-run-link-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const linkedDir = join(dir, 'linked-host');
  symlinkSync(dirname(script), linkedDir, process.platform === 'win32' ? 'junction' : 'dir');
  const run = spawnSync(process.execPath, [resolve(linkedDir, 'run.mjs'), '--runs', '0'], { encoding: 'utf8' });
  assert.equal(run.status, 2, `symlinked invocation exited ${run.status}: ${run.stderr}`);
  assert.match(run.stderr, /UsageError/);
});

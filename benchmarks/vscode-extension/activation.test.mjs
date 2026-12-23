import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from './activation.mjs';

test('activation parseArgs defaults to 5 runs and reads valid flags', () => {
  assert.deepEqual(parseArgs([]), { runs: 5 });
  assert.deepEqual(parseArgs(['--runs', '3', '--out', 'out.json']), { runs: 3, out: 'out.json' });
});

test('activation parseArgs rejects non-integer or non-positive --runs', () => {
  for (const value of ['0', '-1', 'abc', '1.5']) {
    assert.throws(
      () => parseArgs(['--runs', value]),
      (error) => error.name === 'UsageError' && /--runs must be a whole number of at least 1/.test(error.message),
    );
  }
});

test('activation parseArgs rejects missing flag values, unknown flags, and --flag=value', () => {
  assert.throws(() => parseArgs(['--out']), /--out needs a value/);
  assert.throws(() => parseArgs(['--runs', '--out', 'x.json']), /--runs needs a value/);
  assert.throws(() => parseArgs(['--out', '']), /--out needs a value/);
  assert.throws(() => parseArgs(['--run', '2']), /unknown flag --run;/);
  assert.throws(() => parseArgs(['--run=2']), /unknown flag --run=2;/);
  assert.throws(() => parseArgs(['--runs=2']), /pass the value as the next argument \(--runs 2\)/);
});

test('activation.mjs exits 2 on invalid arguments before measuring', () => {
  const script = fileURLToPath(new URL('./activation.mjs', import.meta.url));
  for (const argv of [['--run', '2'], ['--runs=2'], ['--runs', '0']]) {
    const res = spawnSync(process.execPath, [script, ...argv], { encoding: 'utf8' });
    assert.equal(res.status, 2, `${argv.join(' ')} exited ${res.status}: ${res.stderr}`);
    assert.match(res.stderr, /UsageError/);
    assert.equal(res.stdout, '');
  }
});

test('activation.mjs still runs when invoked through a symlinked path', () => {
  const script = fileURLToPath(new URL('./activation.mjs', import.meta.url));
  const tmpDir = mkdtempSync(join(tmpdir(), 'aletheore-activation-link-'));
  const linkedDir = join(tmpDir, 'linked-bench');
  try {
    symlinkSync(dirname(script), linkedDir, process.platform === 'win32' ? 'junction' : 'dir');
    const res = spawnSync(process.execPath, [resolve(linkedDir, 'activation.mjs'), '--runs', '0'], { encoding: 'utf8' });
    assert.equal(res.status, 2, `symlinked invocation exited ${res.status}: ${res.stderr}`);
    assert.match(res.stderr, /UsageError/);
  } finally {
    rmSync(tmpDir, { recursive: true, force: true });
  }
});

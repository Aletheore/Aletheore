import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs, UsageError } from './bench.mjs';
import { DEFAULT_FLOOR_MS } from './gate.mjs';

test('bench parseArgs applies defaults and parses all supported flags', () => {
  assert.deepEqual(parseArgs(['--repo', '.', '--label', 'sample']), {
    repo: resolve('.'),
    label: 'sample',
    samples: 40,
    correctness: 20,
    cold: 5,
    maxRegression: 0.2,
    floorMs: DEFAULT_FLOOR_MS,
  });

  assert.deepEqual(
    parseArgs([
      '--repo',
      '../repo',
      '--label',
      'demo',
      '--samples',
      '10',
      '--correctness',
      '5',
      '--cold',
      '0',
      '--labels',
      'labels.json',
      '--baseline',
      'baseline.json',
      '--max-regression',
      '0.15',
      '--floor-ms',
      '0',
      '--write-baseline',
      '--check',
      'budget.json',
      '--out',
      'out.json',
      '--aletheore',
      '/usr/bin/aletheore',
    ]),
    {
      repo: resolve('../repo'),
      label: 'demo',
      samples: 10,
      correctness: 5,
      cold: 0,
      labels: 'labels.json',
      baseline: 'baseline.json',
      maxRegression: 0.15,
      floorMs: 0,
      writeBaseline: true,
      check: 'budget.json',
      out: 'out.json',
      aletheore: '/usr/bin/aletheore',
    },
  );
});

test('bench parseArgs requires --repo and --label', () => {
  for (const argv of [[], ['--repo', '.'], ['--label', 'demo']]) {
    assert.throws(
      () => parseArgs(argv),
      (error) => error instanceof UsageError && /usage: bench\.mjs --repo <path> --label <name>/.test(error.message),
    );
  }
});

test('bench parseArgs rejects unknown flags, --flag=value, and missing values', () => {
  assert.throws(() => parseArgs(['--repo', '.', '--label', 'x', '--sample', '10']), /unknown flag --sample;/);
  assert.throws(() => parseArgs(['--repo', '.', '--label', 'x', '--sample=10']), /unknown flag --sample=10;/);
  assert.throws(
    () => parseArgs(['--repo', '.', '--label', 'x', '--samples=10']),
    /pass the value as the next argument \(--samples 10\)/,
  );
  assert.throws(
    () => parseArgs(['--repo', '.', '--label', 'x', '--write-baseline=true']),
    /--write-baseline does not take a value/,
  );
  assert.throws(() => parseArgs(['--repo', '.', '--label', 'x', '--out']), /--out needs a value/);
  assert.throws(() => parseArgs(['--repo', '.', '--label', 'x', '--samples', '--out', 'x.json']), /--samples needs a value/);
  assert.throws(() => parseArgs(['--repo', '.', '--label', 'x', '--out', '']), /--out needs a value/);
});

test('bench parseArgs validates numeric integer and finite bounds', () => {
  for (const [flag, badValues] of [
    ['--samples', ['0', '-1', 'abc', '1.5']],
    ['--correctness', ['0', '-2', 'abc', '2.5']],
    ['--cold', ['-1', 'abc', '0.5']],
  ]) {
    for (const value of badValues) {
      assert.throws(
        () => parseArgs(['--repo', '.', '--label', 'x', flag, value]),
        (error) => error instanceof UsageError && error.message.includes(flag),
      );
    }
  }

  for (const [flag, badValues] of [
    ['--max-regression', ['-0.1', 'NaN', 'Infinity', 'abc']],
    ['--floor-ms', ['-1', 'NaN', 'Infinity', 'xyz']],
  ]) {
    for (const value of badValues) {
      assert.throws(
        () => parseArgs(['--repo', '.', '--label', 'x', flag, value]),
        (error) => error instanceof UsageError && error.message.includes(flag),
      );
    }
  }
});

test('bench.mjs exits 2 on invalid arguments before running benchmarks', () => {
  const script = fileURLToPath(new URL('./bench.mjs', import.meta.url));
  for (const argv of [
    ['--repo', '.'],
    ['--repo', '.', '--label', 'x', '--sample', '10'],
    ['--repo', '.', '--label', 'x', '--samples=10'],
    ['--repo', '.', '--label', 'x', '--samples', '0'],
  ]) {
    const res = spawnSync(process.execPath, [script, ...argv], { encoding: 'utf8' });
    assert.equal(res.status, 2, `${argv.join(' ')} exited ${res.status}: ${res.stderr}`);
    assert.match(res.stderr, /UsageError:/);
    assert.equal(res.stdout, '');
  }
});

test('bench.mjs still runs when invoked through a symlinked path', () => {
  const script = fileURLToPath(new URL('./bench.mjs', import.meta.url));
  const tmpDir = mkdtempSync(join(tmpdir(), 'aletheore-bench-link-'));
  const linkedDir = join(tmpDir, 'linked-bench');
  try {
    symlinkSync(dirname(script), linkedDir, process.platform === 'win32' ? 'junction' : 'dir');
    const res = spawnSync(process.execPath, [resolve(linkedDir, 'bench.mjs'), '--repo', '.'], { encoding: 'utf8' });
    assert.equal(res.status, 2, `symlinked invocation exited ${res.status}: ${res.stderr}`);
    assert.match(res.stderr, /UsageError:/);
  } finally {
    rmSync(tmpDir, { recursive: true, force: true });
  }
});

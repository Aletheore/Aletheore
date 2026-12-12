/**
 * The ways the harness could write a file that reads like a measurement while
 * nothing was measured: a missing `--runs`, a zero, a NaN, or a value the next
 * flag swallowed. Each case throws before VS Code is launched.
 *
 *   node --test benchmarks/vscode-extension/host/run.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { parseArgs } from './run.mjs';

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

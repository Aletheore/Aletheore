/**
 * Both outcomes the gate exists for, the noise cases it survives, and the ways
 * it must refuse to pass. Every case names the feature it gates, because the
 * production list is five and a single-feature test would read the other four
 * as a broken harness.
 *
 *   node --test benchmarks/vscode-extension/gate.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateGate, median, medianBaseline, parseArgs, UsageError } from './gate.mjs';

/** A run object shaped like bench.mjs's output, with only the p50s that matter. */
const run = (p50s) => ({
  features: Object.fromEntries(Object.entries(p50s).map(([name, p50]) => [name, { p50 }])),
});

const rowsOf = (gate) => Object.fromEntries(gate.rows.map((row) => [row.feature, row]));

/** Evaluates one named feature, so a missing sibling is not read as a failure. */
const gateFor = (feature, runs, baseline, options = {}) =>
  evaluateGate(runs, baseline, { features: [feature], ...options });

test('median: odd length picks the middle, even length averages the two middles', () => {
  assert.equal(median([3.1, 2.9, 2.8]), 2.9);
  assert.equal(median([2.8, 3.0]), 2.9);
  assert.equal(median([]), null);
});

// Acceptance check 1: the gate does not fail on a rise below the floor.
test('a rise above 20% but under the 1.5 ms floor passes', () => {
  const baseline = run({ secrets: 2.4 });
  const runs = [run({ secrets: 2.9 }), run({ secrets: 2.8 }), run({ secrets: 3.0 })];

  const gate = gateFor('secrets', runs, baseline);
  const row = rowsOf(gate).secrets;

  assert.equal(row.medianP50, 2.9);
  assert.equal(row.limitP50, 2.88, '20% of 2.4 ms is 0.48 ms, so the band is under 1 ms');
  assert.ok(row.medianP50 > row.limitP50, 'this is above the relative limit');
  assert.equal(row.verdict, 'pass');
  assert.match(row.reason, /under the 1\.5ms floor/);
  assert.deepEqual(gate.violations, []);
});

// Acceptance check 2: a deliberate 2x slowdown still fails it.
test('a doubling of a 2.4 ms query fails the gate', () => {
  const baseline = run({ secrets: 2.4 });
  const runs = [run({ secrets: 4.8 }), run({ secrets: 4.9 }), run({ secrets: 5.0 })];

  const gate = gateFor('secrets', runs, baseline);
  const row = rowsOf(gate).secrets;

  assert.equal(row.medianP50, 4.9);
  assert.ok(row.riseMs > gate.floorMs);
  assert.equal(row.verdict, 'fail');
  assert.equal(gate.violations.length, 1);
  assert.match(gate.violations[0], /secrets p50 4\.9ms/);
});

test('a doubling of a slow query fails for the relative limit, not the floor', () => {
  const baseline = run({ testsFor: 644.3 });
  const gate = gateFor('testsFor', [run({ testsFor: 1300 })], baseline);
  const row = rowsOf(gate).testsFor;

  assert.equal(row.verdict, 'fail');
  assert.ok(row.medianP50 > row.limitP50);
  assert.match(row.reason, /\+102%/);
});

test('one noisy run in three does not move the median above the limit', () => {
  const baseline = run({ dependents: 2.8 });
  const runs = [run({ dependents: 2.4 }), run({ dependents: 2.6 }), run({ dependents: 9.0 })];

  const gate = gateFor('dependents', runs, baseline);
  const row = rowsOf(gate).dependents;

  assert.equal(row.medianP50, 2.6);
  assert.equal(row.verdict, 'pass');
  assert.match(row.reason, /within 20%/);
});

test('a slow metric inside 20% passes without leaning on the floor', () => {
  const baseline = run({ testsFor: 644.3 });
  const gate = gateFor('testsFor', [run({ testsFor: 680 })], baseline);

  assert.equal(rowsOf(gate).testsFor.verdict, 'pass');
  assert.match(rowsOf(gate).testsFor.reason, /\+6%/);
});

test('the floor is configurable, so a smaller one catches the same rise', () => {
  const baseline = run({ secrets: 2.4 });
  const gate = gateFor('secrets', [run({ secrets: 2.9 })], baseline, { floorMs: 0.2 });

  assert.equal(rowsOf(gate).secrets.verdict, 'fail');
  assert.equal(gate.violations.length, 1);
});

test('a feature missing from the baseline fails: an ungated feature must not pass', () => {
  const gate = gateFor('cold', [run({ cold: 1234 })], run({ dependents: 2.8 }));
  const row = rowsOf(gate).cold;

  assert.equal(row.verdict, 'fail');
  assert.match(row.reason, /no baseline p50/);
  assert.equal(gate.violations.length, 1);
  assert.match(gate.violations[0], /refresh it with --write-baseline/);
});

test('a feature with no measurement in any run fails: a broken harness must not green the job', () => {
  const gate = gateFor('calls', [run({}), run({})], run({ calls: 3.6 }));

  assert.equal(rowsOf(gate).calls.verdict, 'fail');
  assert.equal(gate.violations.length, 1);
  assert.match(gate.violations[0], /no p50 in any run/);
});

test('the default feature list reads a run that lost four of five features as four failures', () => {
  const gate = evaluateGate([run({ cold: 1200 })], run({ cold: 1234, calls: 3.6 }));

  assert.equal(rowsOf(gate).cold.verdict, 'pass');
  assert.equal(gate.violations.length, 4);
});

test('kebab-case flags land on the camelCase keys the gate reads', () => {
  const args = parseArgs([
    '--repo', '/tmp/repo',
    '--label', 'itsdangerous',
    '--baseline', '/tmp/baseline.json',
    '--floor-ms', '2',
    '--max-regression', '0.1',
    '--run-dir', '/tmp/runs',
  ]);

  assert.equal(args.floorMs, 2);
  assert.equal(args.maxRegression, 0.1);
  assert.equal(args.runDir, resolve('/tmp/runs'));
  assert.equal(args.repo, resolve('/tmp/repo'));
  assert.equal(args.baseline, resolve('/tmp/baseline.json'));
  assert.ok(isAbsolute(args.repo));
});

test('a recorded baseline is the median of its runs, not the first run', () => {
  const runs = [
    run({ secrets: 2.4, cold: 600 }),
    run({ secrets: 9.0, cold: 640 }),
    run({ secrets: 3.0, cold: 620 }),
  ];
  const baseline = medianBaseline(runs);

  assert.equal(baseline.features.secrets.p50, 3.0, 'the 9.0 outlier must not set the baseline');
  assert.equal(baseline.features.cold.p50, 620);
  assert.equal(baseline.baselineRuns.runs, 3);
  assert.throws(() => medianBaseline([]), /at least one run/);
});

test('parseArgs refuses a run count that would measure nothing', () => {
  const base = ['--repo', '/tmp/repo', '--label', 'x', '--baseline', '/tmp/b.json'];
  assert.throws(() => parseArgs([...base, '--runs', '0']), /--runs must be a whole number/);
  assert.throws(() => parseArgs([...base, '--runs', '-1']), /--runs must be a whole number/);
  assert.throws(() => parseArgs([...base, '--runs', 'abc']), /--runs must be a whole number/);
  assert.throws(() => parseArgs([...base, '--runs']), /--runs needs a value/);
  assert.throws(() => parseArgs([...base, '--floor-ms', '--runs', '3']), /--floor-ms needs a value/);
  assert.throws(() => parseArgs([...base, '--floor-ms', 'NaN']), /--floor-ms must be a number/);
  assert.throws(() => parseArgs([...base, '--repo', '']), /--repo needs a value/);
  assert.throws(() => parseArgs([...base, '--baseline', '   ']), /--baseline needs a value/);
});

test('parseArgs rejects unknown flags, --flag=value, and --write-baseline with a value', () => {
  const base = ['--repo', '/tmp/repo', '--label', 'x', '--baseline', '/tmp/b.json'];
  assert.throws(
    () => parseArgs([...base, '--run', '5']),
    (error) => error instanceof UsageError && /unknown flag --run;/.test(error.message),
  );
  assert.throws(
    () => parseArgs([...base, '--run=5']),
    (error) => error instanceof UsageError && /unknown flag --run=5;/.test(error.message),
  );
  assert.throws(
    () => parseArgs([...base, '--runs=5']),
    (error) => error instanceof UsageError && /pass the value as the next argument \(--runs 5\)/.test(error.message),
  );
  assert.throws(
    () => parseArgs([...base, '--write-baseline=true']),
    (error) => error instanceof UsageError && /--write-baseline does not take a value/.test(error.message),
  );
});

test('gate.mjs still runs and exits 2 on bad args when invoked through a symlinked path', (t) => {
  const script = fileURLToPath(new URL('./gate.mjs', import.meta.url));
  const dir = mkdtempSync(join(tmpdir(), 'bench-gate-link-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const linkedDir = join(dir, 'linked-bench');
  symlinkSync(dirname(script), linkedDir, process.platform === 'win32' ? 'junction' : 'dir');
  const run = spawnSync(process.execPath, [resolve(linkedDir, 'gate.mjs'), '--run', '2'], { encoding: 'utf8' });
  assert.equal(run.status, 2, `symlinked invocation exited ${run.status}: ${run.stderr}`);
  assert.match(run.stderr, /UsageError: unknown flag --run;/);
});

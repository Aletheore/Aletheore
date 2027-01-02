/**
 * The host gate's two jobs: let the runner's own noise through, and fail a
 * slower activation or a larger host. The baseline and the clean jobs are the
 * ones the CI runner produced (see RESULTS.md), so the first test is the noise
 * that was seen.
 *
 *   node --test benchmarks/vscode-extension/host/gate.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { evaluateHostGate, hostBaseline, parseArgs } from './gate.mjs';

const host = { platform: 'linux-x64', vscodeVersion: '1.150.0' };
const measurement = (activateMs, hostRssMb, extra = {}) => ({
  ...host,
  runs: 5,
  activateMs: { p50: activateMs },
  hostRssMb: { p50: hostRssMb },
  ...extra,
});
const baseline = measurement(88.83, 194.61);
const verdicts = (gate) => Object.fromEntries(gate.rows.map((row) => [row.metric, row.verdict]));

test('the slowest and the largest clean job the runner produced pass', () => {
  const gate = evaluateHostGate(measurement(144.28, 210.48), baseline);
  assert.deepEqual(gate.violations, []);
  assert.deepEqual(verdicts(gate), { activateMs: 'pass', hostRssMb: 'pass' });
});

test('activation fails above twice the baseline and 150 ms over it, not before', () => {
  // 88.83 ms: twice is 177.66, 150 ms over is 238.83, and both are required.
  assert.equal(evaluateHostGate(measurement(238.83, 194.61), baseline).violations.length, 0);
  const slow = evaluateHostGate(measurement(238.84, 194.61), baseline);
  assert.deepEqual(verdicts(slow), { activateMs: 'fail', hostRssMb: 'pass' });
  assert.match(slow.violations[0], /^activateMs p50 238\.84ms > 238\.83ms \(\+150\.01ms over 88\.83ms\)$/);
});

test('under a small baseline the floor decides, under a large one the ratio does', () => {
  const small = measurement(40, 194.61);
  assert.equal(evaluateHostGate(measurement(190, 194.61), small).violations.length, 0);
  assert.equal(evaluateHostGate(measurement(190.01, 194.61), small).violations.length, 1);
  const large = measurement(200, 194.61);
  assert.equal(evaluateHostGate(measurement(400, 194.61), large).violations.length, 0);
  assert.equal(evaluateHostGate(measurement(400.01, 194.61), large).violations.length, 1);
});

test('host RSS fails above 20% over the baseline', () => {
  // 194.61 MB * 1.2 = 233.53 MB.
  assert.equal(evaluateHostGate(measurement(88.83, 233.53), baseline).violations.length, 0);
  const large = evaluateHostGate(measurement(88.83, 233.54), baseline);
  assert.deepEqual(verdicts(large), { activateMs: 'pass', hostRssMb: 'fail' });
  assert.match(large.violations[0], /^hostRssMb p50 233\.54MB > 233\.53MB/);
});

test('a metric the run or the baseline lacks fails instead of passing unmeasured', () => {
  const noRss = { ...host, activateMs: { p50: 100 } };
  assert.match(evaluateHostGate(noRss, baseline).violations[0], /^hostRssMb: the run has no p50/);
  assert.match(evaluateHostGate(measurement(100, 190), noRss).violations[0], /^hostRssMb: the baseline has no p50/);
  assert.match(evaluateHostGate(measurement(Number.NaN, 190), baseline).violations[0], /^activateMs: the run has no p50/);
  // 0 is what a broken harness writes, not an activation or a host that was measured.
  assert.match(evaluateHostGate(measurement(0, 190), baseline).violations[0], /^activateMs: the run has no p50/);
  assert.match(evaluateHostGate(measurement(100, 190), measurement(100, 0)).violations[0], /^hostRssMb: the baseline has no p50/);
});

test('a run on another platform or VS Code build is refused, not compared', () => {
  for (const [key, value] of [['platform', 'win32-x64'], ['vscodeVersion', '1.151.0']]) {
    assert.throws(
      // Slower and larger than every limit: the refusal is not a verdict on the numbers.
      () => evaluateHostGate(measurement(900, 900, { [key]: value }), baseline),
      (error) => error.message.startsWith(`the baseline was recorded with ${key} ${host[key]} and this run has ${value};`),
    );
  }
});

test('two files that both name no platform or no build are not taken for the same host', () => {
  for (const key of ['platform', 'vscodeVersion']) {
    // Missing, blank, and values that are equal without being a name.
    for (const value of [undefined, '', '  ', null, 123]) {
      const unnamed = { ...measurement(88.83, 194.61), [key]: value };
      assert.throws(() => evaluateHostGate(unnamed, unnamed), new RegExp(`recorded with ${key} `), `${key}: ${value}`);
      assert.throws(() => hostBaseline([unnamed, unnamed]), new RegExp(`must state the same ${key}`), `${key}: ${value}`);
    }
  }
});

test('a baseline is the median of the measurements, so one slow job does not set it', () => {
  const recorded = hostBaseline([measurement(84.3, 192.93), measurement(144.28, 210.48), measurement(115.42, 193.69)]);
  assert.equal(recorded.activateMs.p50, 115.42);
  assert.equal(recorded.hostRssMb.p50, 193.69);
  assert.equal(recorded.platform, 'linux-x64');
  assert.equal(recorded.vscodeVersion, '1.150.0');
  assert.deepEqual(recorded.baselineOf, { measurements: 3, launches: 15, p50: 'median of the measurements\' p50s' });
  // An even count takes the mean of the two middle values.
  assert.equal(hostBaseline([measurement(100, 190), measurement(120, 200)]).activateMs.p50, 110);
});

test('a baseline is refused for measurements of different hosts or without a metric', () => {
  assert.throws(() => hostBaseline([]), /at least one measurement/);
  assert.throws(
    () => hostBaseline([measurement(100, 190), measurement(100, 190, { vscodeVersion: '1.151.0' })]),
    /must state the same vscodeVersion/,
  );
  assert.throws(() => hostBaseline([{ ...host, activateMs: { p50: 100 } }]), /no hostRssMb p50/);
  // A baseline of 0 would be read as a missing one by every later run.
  assert.throws(() => hostBaseline([measurement(100, 190), measurement(0, 190)]), /no activateMs p50/);
  assert.throws(() => hostBaseline([measurement(100, -1)]), /no hostRssMb p50/);
});

test('the command line needs a baseline and a measurement, and knows its flags', () => {
  assert.deepEqual(parseArgs(['--baseline', 'b.json', '--measured', 'm.json', '--out', 'o.json']), {
    measured: ['m.json'],
    writeBaseline: false,
    baseline: 'b.json',
    out: 'o.json',
  });
  assert.deepEqual(
    parseArgs(['--write-baseline', '--baseline', 'b.json', '--measured', 'a.json', '--measured', 'c.json']).measured,
    ['a.json', 'c.json'],
  );
  assert.throws(() => parseArgs(['--baseline', 'b.json']), /usage: gate\.mjs/);
  assert.throws(() => parseArgs(['--measured', 'm.json']), /usage: gate\.mjs/);
  assert.throws(() => parseArgs(['--baseline', 'b.json', '--measure', 'm.json']), /unknown flag --measure;/);
  assert.throws(() => parseArgs(['--baseline=b.json', '--measured', 'm.json']), /pass the value as the next argument \(--baseline b\.json\)/);
  assert.throws(() => parseArgs(['--write-baseline=true', '--baseline', 'b.json', '--measured', 'm.json']), /--write-baseline does not take a value/);
  assert.throws(() => parseArgs(['--baseline', '--measured', 'm.json']), /--baseline needs a value/);
  assert.throws(
    () => parseArgs(['--baseline', 'b.json', '--measured', 'a.json', '--measured', 'c.json']),
    /compares one measurement/,
  );
});

test('the process exits 0 on a pass, 1 on a regression and 2 on a bad input', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'host-gate-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const write = (name, value) => {
    const path = join(dir, name);
    writeFileSync(path, JSON.stringify(value));
    return path;
  };
  const gate = fileURLToPath(new URL('./gate.mjs', import.meta.url));
  const run = (...argv) => spawnSync(process.execPath, [gate, ...argv], { encoding: 'utf8' });

  // A baseline written from two jobs, then read back by the gate.
  const recorded = join(dir, 'baseline.json');
  const written = run(
    '--write-baseline', '--baseline', recorded,
    '--measured', write('a.json', measurement(100, 190)), '--measured', write('b.json', measurement(120, 200)),
  );
  assert.equal(written.status, 0, written.stderr);
  assert.equal(JSON.parse(readFileSync(recorded, 'utf8')).activateMs.p50, 110);

  const out = join(dir, 'gate.json');
  const pass = run('--baseline', recorded, '--measured', write('clean.json', measurement(130, 205)), '--out', out);
  assert.equal(pass.status, 0, pass.stderr);
  assert.match(pass.stdout, /host gate: passed/);
  assert.deepEqual(JSON.parse(readFileSync(out, 'utf8')).violations, []);

  const slow = run('--baseline', recorded, '--measured', write('slow.json', measurement(400, 205)));
  assert.equal(slow.status, 1, slow.stderr);
  assert.match(slow.stderr, /REGRESSION: activateMs p50 400ms > 260ms/);

  const large = run('--baseline', recorded, '--measured', write('large.json', measurement(130, 300)));
  assert.equal(large.status, 1, large.stderr);
  assert.match(large.stderr, /REGRESSION: hostRssMb p50 300MB > 234MB/);

  const otherBuild = run('--baseline', recorded, '--measured', write('bumped.json', measurement(130, 205, { vscodeVersion: '1.151.0' })));
  assert.equal(otherBuild.status, 2, otherBuild.stderr);
  assert.match(otherBuild.stderr, /vscodeVersion 1\.150\.0 and this run has 1\.151\.0/);
  assert.equal(run('--baseline', join(dir, 'missing.json'), '--measured', join(dir, 'clean.json')).status, 2);
  assert.equal(run('--baseline', recorded).status, 2);
});

test('host/gate.mjs still runs when invoked through a symlinked path', (t) => {
  const gate = fileURLToPath(new URL('./gate.mjs', import.meta.url));
  const dir = mkdtempSync(join(tmpdir(), 'host-gate-link-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const linkedDir = join(dir, 'linked-host');
  symlinkSync(dirname(gate), linkedDir, process.platform === 'win32' ? 'junction' : 'dir');
  const run = spawnSync(process.execPath, [resolve(linkedDir, 'gate.mjs'), '--baseline', 'b.json'], { encoding: 'utf8' });
  assert.equal(run.status, 2, `symlinked invocation exited ${run.status}: ${run.stderr}`);
  assert.match(run.stderr, /HOST GATE FAILED:/);
});

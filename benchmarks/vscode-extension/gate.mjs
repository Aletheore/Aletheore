/**
 * The CI gate for the extension benchmark: several runs, the median p50 of
 * each, and an absolute floor under which a rise is ignored.
 *
 * Two things make a single run a bad gate. A warm query answered in 2.4 ms has
 * a 20% band of 0.5 ms — below the shared runner's own jitter — and one noisy
 * run moves the number that decides the whole job. So the gate:
 *
 *   1. runs `bench.mjs` N times and takes the median of each p50,
 *   2. fails only when that median is above `baseline * (1 + maxRegression)`
 *      AND the absolute rise is above `--floor-ms` (default 1.5 ms).
 *
 * Both conditions are required, so a slow-but-small metric (2-4 ms) is not
 * failed by jitter, while a real doubling of it still is: 2.4 ms -> 4.8 ms is
 * a 2.4 ms rise, above the floor.
 *
 * Usage: node benchmarks/vscode-extension/gate.mjs --repo <dir> --label <name>
 *   --baseline <file> [--labels <file>] [--runs 3] [--floor-ms 1.5] [--out <file>]
 *
 * Exit codes: 0 the gate passed, 1 a regression, 2 the harness itself failed.
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const BENCH = resolve(here, 'bench.mjs');

/** The features the gate reads. Static analysis has no latency p50. */
export const GATED_FEATURES = ['cold', 'dependents', 'calls', 'secrets', 'testsFor'];
export const DEFAULT_MAX_REGRESSION = 0.2;
export const DEFAULT_FLOOR_MS = 1.5;

const round = (value) => Math.round(value * 100) / 100;

/** Middle value of an odd-length list, mean of the two middles for an even one. */
export function median(values) {
  if (!Array.isArray(values) || values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) {
    return round(sorted[middle]);
  }
  return round((sorted[middle - 1] + sorted[middle]) / 2);
}

/**
 * Compares the median p50 of several runs with a recorded baseline.
 *
 * Pure: it reads no file and spawns nothing, so the two outcomes the issue asks
 * for (a rise under the floor passes, a 2x slowdown fails) are unit-testable
 * without a runner.
 */
export function evaluateGate(runs, baseline, options = {}) {
  const maxRegression = options.maxRegression ?? DEFAULT_MAX_REGRESSION;
  const floorMs = options.floorMs ?? DEFAULT_FLOOR_MS;
  const features = options.features ?? GATED_FEATURES;
  const rows = [];
  const violations = [];

  for (const name of features) {
    const recorded = baseline?.features?.[name]?.p50;
    const measured = runs
      .map((run) => run?.features?.[name]?.p50)
      .filter((value) => typeof value === 'number' && Number.isFinite(value));
    const row = {
      feature: name,
      baselineP50: typeof recorded === 'number' ? recorded : null,
      runs: measured,
      medianP50: null,
      limitP50: null,
      riseMs: null,
      verdict: 'skipped',
      reason: '',
    };

    if (measured.length === 0) {
      // A feature that disappears is a broken harness, not a pass.
      row.verdict = 'fail';
      row.reason = 'no p50 in any run — the benchmark produced nothing to compare';
      violations.push(`${name}: no p50 in any run (the benchmark did not measure this feature)`);
      rows.push(row);
      continue;
    }
    row.medianP50 = median(measured);
    if (typeof recorded !== 'number' || recorded <= 0) {
      // An ungated feature is an ungated feature: a baseline entry that went missing would turn it off silently.
      row.verdict = 'fail';
      row.reason = 'no baseline p50 for this feature — refresh the baseline with --write-baseline';
      violations.push(`${name}: the baseline has no p50 for this feature (refresh it with --write-baseline)`);
      rows.push(row);
      continue;
    }

    row.limitP50 = round(recorded * (1 + maxRegression));
    row.riseMs = round(row.medianP50 - recorded);
    const percent = Math.round((row.medianP50 / recorded - 1) * 100);

    if (row.medianP50 <= row.limitP50) {
      row.verdict = 'pass';
      row.reason = `median within ${Math.round(maxRegression * 100)}% of the baseline (${percent >= 0 ? '+' : ''}${percent}%)`;
    } else if (row.riseMs <= floorMs) {
      row.verdict = 'pass';
      row.reason = `+${row.riseMs}ms over the baseline is above ${Math.round(maxRegression * 100)}% but under the ${floorMs}ms floor`;
    } else {
      row.verdict = 'fail';
      row.reason = `median ${row.medianP50}ms > ${row.limitP50}ms (+${percent}% over ${recorded}ms, +${row.riseMs}ms > ${floorMs}ms floor)`;
      violations.push(
        `${name} p50 ${row.medianP50}ms > ${row.limitP50}ms (median of ${measured.length} runs; +${percent}% over ${recorded}ms, `
          + `+${row.riseMs}ms over the ${floorMs}ms floor)`,
      );
    }
    rows.push(row);
  }

  return { runs: runs.length, maxRegression, floorMs, rows, violations };
}

/**
 * The recorded runs' median p50 per feature; one noisy run must not set the
 * number every later run is compared with. Everything else comes from run one.
 */
export function medianBaseline(recorded) {
  if (!Array.isArray(recorded) || recorded.length === 0) {
    throw new Error('medianBaseline needs at least one run');
  }
  const base = structuredClone(recorded[0]);
  for (const name of Object.keys(base.features ?? {})) {
    const values = recorded
      .map((run) => run?.features?.[name]?.p50)
      .filter((value) => typeof value === 'number' && Number.isFinite(value));
    if (values.length > 0) {
      base.features[name].p50 = median(values);
    }
  }
  base.baselineRuns = { runs: recorded.length, p50: 'median of the recorded runs' };
  base.generatedAt = new Date().toISOString();
  return base;
}

export class UsageError extends Error {
  constructor(message) {
    super(message);
    this.name = 'UsageError';
  }
}

const VALUE_FLAGS = {
  '--repo': 'repo',
  '--label': 'label',
  '--baseline': 'baseline',
  '--labels': 'labels',
  '--runs': 'runs',
  '--floor-ms': 'floorMs',
  '--max-regression': 'maxRegression',
  '--samples': 'samples',
  '--correctness': 'correctness',
  '--cold': 'cold',
  '--aletheore': 'aletheore',
  '--run-dir': 'runDir',
  '--out': 'out',
};

const NUMERIC_FLAGS = new Set(['runs', 'maxRegression', 'floorMs', 'samples', 'correctness', 'cold']);

export function parseArgs(argv) {
  const args = {
    runs: 3,
    maxRegression: DEFAULT_MAX_REGRESSION,
    floorMs: DEFAULT_FLOOR_MS,
    samples: 20,
    correctness: 10,
    cold: 3,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    const [flag] = token.split('=');
    if (flag === '--write-baseline') {
      if (token !== flag) {
        throw new UsageError(`${token}: --write-baseline does not take a value`);
      }
      args.writeBaseline = true;
      continue;
    }
    if (!Object.hasOwn(VALUE_FLAGS, flag)) {
      const known = [...Object.keys(VALUE_FLAGS), '--write-baseline'].join(', ');
      throw new UsageError(`unknown flag ${token}; the flags are ${known}`);
    }
    if (token !== flag) {
      throw new UsageError(`${token}: pass the value as the next argument (${token.replace('=', ' ')})`);
    }
    const value = argv[i + 1];
    // A flag at the end of the line, or followed by another flag, is a usage error.
    if (value === undefined || value.trim() === '' || value.startsWith('--')) {
      throw new UsageError(`${flag} needs a value`);
    }
    i += 1;
    const key = VALUE_FLAGS[flag];
    args[key] = NUMERIC_FLAGS.has(key) ? Number(value) : value;
  }
  if (!args.repo || !args.label || !args.baseline) {
    throw new UsageError(
      'usage: gate.mjs --repo <path> --label <name> --baseline <file> [--labels file] [--runs 3] '
        + '[--floor-ms 1.5] [--max-regression 0.2] [--samples 20] [--correctness 10] [--cold 3] '
        + '[--aletheore <bin>] [--run-dir <dir>] [--out <file>]',
    );
  }
  // Validated before the run: `--runs 0` would measure nothing and report a pass.
  const wholeAtLeastOne = (name) => {
    if (!Number.isInteger(args[name]) || args[name] < 1) {
      throw new UsageError(`--${name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)} must be a whole number of at least 1 (got ${args[name]})`);
    }
  };
  for (const name of ['runs', 'samples', 'correctness', 'cold']) wholeAtLeastOne(name);
  for (const name of ['maxRegression', 'floorMs']) {
    if (!Number.isFinite(args[name]) || args[name] < 0) {
      throw new UsageError(`--${name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)} must be a number of at least 0 (got ${args[name]})`);
    }
  }
  args.repo = resolve(args.repo);
  args.baseline = resolve(args.baseline);
  args.runDir = resolve(args.runDir ?? resolve(here, 'results', 'gate-runs'));
  args.out = resolve(args.out ?? resolve(here, 'results', `${args.label}-gate.json`));
  return args;
}

function runBenchOnce(args, index) {
  const out = resolve(args.runDir, `${args.label}-run-${index}.json`);
  const argv = [
    BENCH,
    '--repo', args.repo,
    '--label', args.label,
    '--samples', String(args.samples),
    '--correctness', String(args.correctness),
    '--cold', String(args.cold),
    '--out', out,
  ];
  if (args.labels) argv.push('--labels', resolve(args.labels));
  if (args.aletheore) argv.push('--aletheore', args.aletheore);
  // The bench prints its JSON and its own diagnostics; keep them in the log.
  execFileSync(process.execPath, argv, { stdio: 'inherit' });
  return JSON.parse(readFileSync(out, 'utf8'));
}

function printTable(gate) {
  const pad = (value, width) => String(value).padEnd(width);
  console.log('');
  console.log(`${pad('feature', 12)}${pad('baseline', 10)}${pad('median', 9)}${pad('limit', 9)}${pad('rise', 8)}verdict`);
  for (const row of gate.rows) {
    const shown = row.verdict === 'skipped' ? 'skipped' : `${row.verdict} — ${row.reason}`;
    console.log(
      `${pad(row.feature, 12)}${pad(row.baselineP50 ?? '-', 10)}${pad(row.medianP50 ?? '-', 9)}`
        + `${pad(row.limitP50 ?? '-', 9)}${pad(row.riseMs ?? '-', 8)}${shown}`,
    );
  }
  console.log('');
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  mkdirSync(args.runDir, { recursive: true });

  if (!existsSync(args.baseline)) {
    // The baseline belongs to the runner class that recorded it. A new class
    // arms the gate by recording its own baseline, instead of failing for being
    // a different machine.
    if (!args.writeBaseline) {
      throw new Error(
        `baseline ${args.baseline} does not exist; record one on this runner class with `
          + '`gate.mjs --write-baseline` and commit it before arming the gate',
      );
    }
    const recorded = [];
    for (let index = 1; index <= args.runs; index += 1) {
      console.log(`baseline run ${index}/${args.runs} …`);
      recorded.push(runBenchOnce(args, index));
    }
    const baselineResult = medianBaseline(recorded);
    mkdirSync(dirname(args.baseline), { recursive: true });
    writeFileSync(args.baseline, `${JSON.stringify(baselineResult, null, 2)}\n`);
    console.error(`BASELINE WRITTEN: ${args.baseline} (median of ${args.runs} runs)`);
    console.error('Commit that file to arm the gate on this runner class.');
    return;
  }
  const baseline = JSON.parse(readFileSync(args.baseline, 'utf8'));

  const runs = [];
  for (let index = 1; index <= args.runs; index += 1) {
    console.log(`run ${index}/${args.runs} …`);
    runs.push(runBenchOnce(args, index));
  }

  const gate = evaluateGate(runs, baseline, {
    maxRegression: args.maxRegression,
    floorMs: args.floorMs,
  });
  const result = {
    label: args.label,
    repo: args.repo,
    baseline: { path: args.baseline, generatedAt: baseline.generatedAt ?? null, platform: baseline.platform ?? null },
    runs: args.runs,
    maxRegression: args.maxRegression,
    floorMs: args.floorMs,
    generatedAt: new Date().toISOString(),
    gate,
    violations: gate.violations,
  };
  mkdirSync(dirname(args.out), { recursive: true });
  writeFileSync(args.out, `${JSON.stringify(result, null, 2)}\n`);

  printTable(gate);
  if (gate.violations.length > 0) {
    for (const violation of gate.violations) console.error(`REGRESSION: ${violation}`);
    console.error(`gate: FAILED (${gate.violations.length} violation(s)); details in ${args.out}`);
    process.exitCode = 1;
    return;
  }
  const failed = gate.rows.filter((row) => row.verdict === 'fail').length;
  console.log(`gate: passed (${gate.rows.length - failed}/${gate.rows.length} feature(s) within baseline or floor); details in ${args.out}`);
}

function isMainModule(entryArg = process.argv[1], moduleUrl = import.meta.url) {
  if (!entryArg) return false;
  try {
    return realpathSync(resolve(entryArg)) === realpathSync(fileURLToPath(moduleUrl));
  } catch {
    return pathToFileURL(resolve(entryArg)).href === moduleUrl;
  }
}

if (isMainModule()) {
  main().catch((error) => {
    console.error('GATE FAILED:', error);
    process.exit(2);
  });
}

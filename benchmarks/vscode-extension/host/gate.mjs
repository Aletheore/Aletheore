/**
 * The CI gate for the real extension host: compares one `run.mjs` measurement
 * with a baseline recorded on the same runner class.
 *
 * `run.mjs` already takes the median of several launches. This reads that
 * median for activation and for the host's RSS and fails when it is above
 * `baseline * (1 + maxRegression)` AND the rise is above the metric's floor,
 * the rule `../gate.mjs` uses for the transport p50s. The limits are wider
 * than there because the host is noisier: see `HOST_LIMITS`.
 *
 * A baseline is only comparable with a run on the same platform and the same
 * VS Code build, so a run on another one is refused (exit 2) instead of being
 * compared.
 *
 *   node benchmarks/vscode-extension/host/gate.mjs --baseline <file> --measured <file> [--out <file>]
 *   node benchmarks/vscode-extension/host/gate.mjs --baseline <file> --write-baseline \
 *     --measured <file> [--measured <file> ...]
 *
 * Exit codes: 0 the gate passed (or the baseline was written), 1 a regression,
 * 2 the command line, an input file or the baseline's host was wrong.
 */
import { mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { median } from '../gate.mjs';

/**
 * Seven jobs of five launches each on `ubuntu-latest` gave an activation
 * median between 75 and 144 ms, with single launches between 48 and 367 ms:
 * the 20% band of `../gate.mjs` would fail clean runs. RSS medians were 193 to
 * 210 MB and no launch was above 220 MB, so 20% is clear of that noise.
 * `RESULTS.md` has the table these limits come from.
 */
export const HOST_LIMITS = {
  activateMs: { maxRegression: 1, floor: 150, unit: 'ms' },
  hostRssMb: { maxRegression: 0.2, floor: 0, unit: 'MB' },
};

/** What makes two measurements comparable. */
const SAME_HOST = ['platform', 'vscodeVersion'];

const round = (value) => Math.round(value * 100) / 100;
/** A platform or a build the file names: a blank or a number names none. */
const isNamed = (value) => typeof value === 'string' && value.trim() !== '';
/** A p50 the harness can have measured: neither an activation nor an RSS is 0. */
const isMeasured = (value) => typeof value === 'number' && Number.isFinite(value) && value > 0;

/**
 * Compares a measurement with a baseline.
 *
 * Pure: it reads no file and launches nothing, so the outcomes are
 * unit-testable without a runner.
 */
export function evaluateHostGate(measured, baseline, limits = HOST_LIMITS) {
  const rows = [];
  const violations = [];

  for (const key of SAME_HOST) {
    // Not a regression: the two numbers are of different hosts. Two files
    // that both name none are not known to be of the same one.
    if (!isNamed(baseline?.[key]) || measured?.[key] !== baseline[key]) {
      throw new Error(
        `the baseline was recorded with ${key} ${baseline?.[key]} and this run has ${measured?.[key]}; `
          + 'record a baseline for this host with --write-baseline',
      );
    }
  }

  for (const [metric, limit] of Object.entries(limits)) {
    const recorded = baseline?.[metric]?.p50;
    const value = measured?.[metric]?.p50;
    const row = { metric, unit: limit.unit, baseline: null, measured: null, limit: null, rise: null, verdict: 'fail', reason: '' };
    rows.push(row);

    if (!isMeasured(value)) {
      // A metric that disappears is a broken harness, not a pass.
      row.reason = 'the run has no p50 for this metric';
      violations.push(`${metric}: the run has no p50 (the harness did not measure it)`);
      continue;
    }
    row.measured = value;
    if (!isMeasured(recorded)) {
      // A baseline entry that went missing would turn the gate off silently.
      row.reason = 'the baseline has no p50 for this metric';
      violations.push(`${metric}: the baseline has no p50 (refresh it with --write-baseline)`);
      continue;
    }
    row.baseline = recorded;
    row.limit = round(Math.max(recorded * (1 + limit.maxRegression), recorded + limit.floor));
    row.rise = round(value - recorded);

    if (value <= row.limit) {
      row.verdict = 'pass';
      row.reason = `within ${row.limit}${limit.unit}`;
    } else {
      row.reason = `${value}${limit.unit} > ${row.limit}${limit.unit} (+${row.rise}${limit.unit} over ${recorded}${limit.unit})`;
      violations.push(`${metric} p50 ${row.reason}`);
    }
  }
  return { rows, violations };
}

/**
 * A baseline from one or more measurements of the same host: the median of
 * their p50s, so one slow job does not set the number every later run is
 * compared with.
 */
export function hostBaseline(measurements) {
  if (!Array.isArray(measurements) || measurements.length === 0) {
    throw new Error('a baseline needs at least one measurement');
  }
  const [first] = measurements;
  const baseline = {};
  for (const key of SAME_HOST) {
    if (!isNamed(first?.[key]) || measurements.some((measurement) => measurement?.[key] !== first[key])) {
      throw new Error(`every measurement must state the same ${key}; a baseline is for one host`);
    }
    baseline[key] = first[key];
  }
  for (const metric of Object.keys(HOST_LIMITS)) {
    const values = measurements.map((measurement) => measurement?.[metric]?.p50);
    // The gate would read a baseline of 0 as a missing one on every later run.
    if (!values.every(isMeasured)) {
      throw new Error(`a measurement has no ${metric} p50`);
    }
    baseline[metric] = { p50: median(values) };
  }
  baseline.baselineOf = {
    measurements: measurements.length,
    launches: measurements.reduce((total, measurement) => total + (measurement.runs ?? 0), 0),
    p50: 'median of the measurements\' p50s',
  };
  baseline.generatedAt = new Date().toISOString();
  return baseline;
}

const USAGE = 'usage: gate.mjs --baseline <file> --measured <file> [--measured <file> ...] [--out <file>] [--write-baseline]';

export function parseArgs(argv) {
  const args = { measured: [], writeBaseline: false };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    const [flag] = token.split('=');
    if (flag === '--write-baseline') {
      if (token !== flag) {
        throw new Error(`${token}: --write-baseline does not take a value`);
      }
      args.writeBaseline = true;
      continue;
    }
    if (!['--baseline', '--measured', '--out'].includes(flag)) {
      throw new Error(`unknown flag ${token}; ${USAGE}`);
    }
    if (token !== flag) {
      throw new Error(`${token}: pass the value as the next argument (${token.replace('=', ' ')})`);
    }
    const value = argv[i + 1];
    if (value === undefined || value.trim() === '' || value.startsWith('--')) {
      throw new Error(`${flag} needs a value`);
    }
    i += 1;
    if (flag === '--measured') args.measured.push(value);
    else args[flag.slice(2)] = value;
  }
  if (!args.baseline || args.measured.length === 0) {
    throw new Error(USAGE);
  }
  // Several measurements make a baseline; the gate compares one run.
  if (!args.writeBaseline && args.measured.length > 1) {
    throw new Error('the gate compares one measurement; several --measured are for --write-baseline');
  }
  return args;
}

const readJson = (path) => JSON.parse(readFileSync(resolve(path), 'utf8'));

function main() {
  const args = parseArgs(process.argv.slice(2));
  const measurements = args.measured.map(readJson);

  if (args.writeBaseline) {
    const baseline = hostBaseline(measurements);
    mkdirSync(dirname(resolve(args.baseline)), { recursive: true });
    writeFileSync(resolve(args.baseline), `${JSON.stringify(baseline, null, 2)}\n`);
    console.log(`baseline written: ${args.baseline} (median of ${measurements.length} measurement(s))`);
    return;
  }

  const gate = evaluateHostGate(measurements[0], readJson(args.baseline));
  if (args.out) {
    mkdirSync(dirname(resolve(args.out)), { recursive: true });
    writeFileSync(resolve(args.out), `${JSON.stringify({ ...gate, generatedAt: new Date().toISOString() }, null, 2)}\n`);
  }
  for (const row of gate.rows) {
    console.log(`${row.metric}: baseline ${row.baseline ?? '-'} measured ${row.measured ?? '-'} ${row.verdict} (${row.reason})`);
  }
  if (gate.violations.length > 0) {
    for (const violation of gate.violations) console.error(`REGRESSION: ${violation}`);
    console.error(`host gate: FAILED (${gate.violations.length} violation(s))`);
    process.exitCode = 1;
    return;
  }
  console.log(`host gate: passed (${gate.rows.length} metric(s) within the baseline's limits)`);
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
  try {
    main();
  } catch (error) {
    console.error('HOST GATE FAILED:', error);
    // 2 is a bad command line, input file or baseline host; 1 is a regression, set above.
    process.exit(2);
  }
}

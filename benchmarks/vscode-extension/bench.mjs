/**
 * Benchmark for the VS Code extension's transports.
 *
 * It measures the extension's own client code (the compiled `vscode/out`
 * modules), not a reimplementation: cold start, warm latency per feature, and
 * whether each MCP answer equals the CLI's answer for the same query.
 *
 * Usage:
 *   node benchmarks/vscode-extension/bench.mjs --repo ../django --label django-5.1 \
 *     --samples 40 --correctness 20 --cold 5 --out benchmarks/vscode-extension/results/django.json
 *
 * The repository must already be scanned (`.aletheore/air.json` exists) and
 * checked out at the pinned commit named in RESULTS.md.
 */
import { execFileSync, execSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { performance } from 'node:perf_hooks';

const here = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(here, '..', '..');
const require = createRequire(import.meta.url);
const { McpClient, decodeToolText } = require(resolve(REPO_ROOT, 'vscode/out/src/mcp.js'));
const { resolveExecutable, runJson, runText } = require(resolve(REPO_ROOT, 'vscode/out/src/cli.js'));

function parseArgs(argv) {
  const args = { samples: 40, correctness: 20, cold: 5, maxRegression: 0.2 };
  for (let i = 0; i < argv.length; i += 1) {
    const key = argv[i].replace(/^--/, '');
    if (key === 'write-baseline') {
      args.writeBaseline = true;
      continue;
    }
    const value = argv[i + 1];
    i += 1;
    args[key] = ['samples', 'correctness', 'cold', 'max-regression'].includes(key) ? Number(value) : value;
  }
  if (!args.repo || !args.label) {
    throw new Error(
      'usage: bench.mjs --repo <path> --label <name> [--samples N] [--correctness N] [--cold N] '
        + '[--labels file] [--baseline file] [--max-regression 0.2] [--write-baseline] [--out file]',
    );
  }
  args.repo = resolve(args.repo);
  return args;
}

function percentile(values, p) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return round(sorted[index]);
}

const round = (value) => Math.round(value * 10) / 10;

async function timed(fn) {
  const start = performance.now();
  const value = await fn();
  return { ms: performance.now() - start, value };
}

/** Parses either a JSON document or a TOON payload, whichever the command printed. */
function parseLoose(text) {
  const trimmed = text.trim();
  if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
    return JSON.parse(trimmed);
  }
  const jsonLine = trimmed.split('\n').reverse().find((line) => line.trim().startsWith('[') || line.trim().startsWith('{'));
  if (jsonLine) {
    return JSON.parse(jsonLine);
  }
  return decodeToolText(trimmed);
}

/** Files the scan actually indexed: the clusters are the public record of that. */
function listFiles(repo) {
  const source = /\.(py|js|ts|tsx|jsx|go|java|rb)$/;
  try {
    const air = JSON.parse(readFileSync(`${repo}/.aletheore/air.json`, 'utf8'));
    const clusters = air?.architecture?.clusters || [];
    const indexed = new Set();
    for (const cluster of clusters) {
      for (const file of cluster.modules || []) {
        if (source.test(file)) indexed.add(file);
      }
    }
    if (indexed.size > 0) return [...indexed].sort();
  } catch {
    // fall through to the checkout, which is a superset
  }
  const out = execFileSync('git', ['-C', repo, 'ls-files'], { encoding: 'utf8', maxBuffer: 64 * 1024 * 1024 });
  return out.split('\n').filter((file) => file && source.test(file));
}

function sample(items, count, seed) {
  if (items.length <= count) return [...items];
  const out = [];
  let state = seed >>> 0;
  const used = new Set();
  while (out.length < count) {
    state = (state * 1664525 + 1013904223) >>> 0;
    const index = state % items.length;
    if (!used.has(index)) {
      used.add(index);
      out.push(items[index]);
    }
  }
  return out;
}

function firstSymbol(repo, file, executable) {
  try {
    const text = execFileSync(
      executable.command,
      ['query', 'symbols', file, '--path', repo],
      { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore'] },
    );
    const parsed = parseLoose(text);
    const groups = ['functions', 'classes', 'methods'];
    for (const group of groups) {
      const entries = parsed?.[group];
      if (Array.isArray(entries) && entries.length > 0 && entries[0].name) {
        return entries[0].name;
      }
    }
  } catch {
    return undefined;
  }
  return undefined;
}

function edgeKey(edge) {
  return `${edge.from}|${edge.caller}|${edge.to}|${edge.callee}`;
}

/**
 * Identity of one secret finding. The path is made repository-relative (an
 * absolute path under the repository is stripped, `./` and backslashes are
 * normalised) and the line is compared as a number, so the same finding
 * reported in two spellings gets the same key.
 */
function secretKey(finding, repoRoot) {
  let file = String(finding?.path ?? '').replace(/\\/g, '/').replace(/^\.\//, '').trim();
  const root = String(repoRoot ?? '').replace(/\\/g, '/').replace(/\/+$/, '');
  if (root && file.startsWith(`${root}/`)) {
    file = file.slice(root.length + 1);
  }
  const line = Number(finding?.line);
  const kind = finding?.secret_type ?? finding?.rule_id ?? finding?.type ?? '';
  return `${file}|${Number.isFinite(line) ? line : ''}|${kind}`;
}

/** Keys in `a` that `b` does not cover, counting duplicates (multiset difference). */
function missingFrom(a, b) {
  const left = new Map();
  for (const key of b) {
    left.set(key, (left.get(key) || 0) + 1);
  }
  const missing = [];
  for (const key of a) {
    const count = left.get(key) || 0;
    if (count > 0) {
      left.set(key, count - 1);
    } else {
      missing.push(key);
    }
  }
  return missing;
}

function sameList(a, b) {
  const left = [...(a || [])].sort();
  const right = [...(b || [])].sort();
  return left.length === right.length && left.every((item, index) => item === right[index]);
}

/**
 * The benchmark usually runs from the project checkout while the repository
 * under test is a separate clone, so the project's own virtualenv is the last
 * fallback before PATH.
 */
function resolveBenchExecutable(repo, override) {
  if (override) return { command: override, args: [] };
  const fromRepo = resolveExecutable(repo, '');
  if (fromRepo.command !== 'aletheore') return fromRepo;
  const project = resolve(REPO_ROOT, '.venv', 'bin', 'aletheore');
  if (existsSync(project)) return { command: project, args: [] };
  return fromRepo;
}

function checkBudgets(result, budgets) {
  const violations = [];
  const over = (name, value, ceiling, unit) => {
    if (typeof value === 'number' && typeof ceiling === 'number' && value > ceiling) {
      violations.push(`${name} ${value}${unit} > ${ceiling}${unit}`);
    }
  };
  over('cold p50', result.features.cold.p50, budgets.coldP50Ms, 'ms');
  over('dependents p50', result.features.dependents.p50, budgets.dependentsP50Ms, 'ms');
  over('secrets p50', result.features.secrets.p50, budgets.secretsP50Ms, 'ms');
  over('calls p50', result.features.calls.p50, budgets.callsP50Ms, 'ms');
  over('tests-for p50', result.features.testsFor.p50, budgets.testsForP50Ms, 'ms');
  over('server RSS', result.serverRssKb, budgets.serverRssKb, 'kB');
  for (const name of ['dependents', 'calls', 'secrets']) {
    const correctness = result.features[name].correctness;
    over(`${name} mismatches`, correctness.mismatches, budgets.maxMismatches, '');
    over(`${name} subset violations`, correctness.subsetViolations || 0, budgets.maxSubsetViolations, '');
  }
  return violations;
}

/**
 * The CI gate: every p50 that is within `maxRegression` of the baseline is a
 * pass, anything above it is a red run. The baseline is a file recorded on the
 * same runner class, so the comparison is like for like — an absolute ceiling
 * would fail on a slower runner for reasons that have nothing to do with a
 * regression.
 */
function checkRegression(result, baseline, maxRegression) {
  const violations = [];
  for (const name of ['cold', 'dependents', 'calls', 'secrets', 'testsFor']) {
    const current = result.features[name]?.p50;
    const recorded = baseline.features?.[name]?.p50;
    if (typeof current !== 'number' || typeof recorded !== 'number' || recorded <= 0) {
      continue;
    }
    const limit = recorded * (1 + maxRegression);
    if (current > limit) {
      const percent = Math.round((current / recorded - 1) * 100);
      violations.push(`${name} p50 ${current}ms > ${round(limit)}ms (+${percent}% over ${recorded}ms)`);
    }
  }
  return violations;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const repo = args.repo;
  const executable = resolveBenchExecutable(repo, args.aletheore);
  const files = listFiles(repo);
  if (files.length === 0) throw new Error(`no source files under ${repo}`);

  const commit = execSync('git rev-parse --short HEAD', { cwd: repo, encoding: 'utf8' }).trim();
  const version = execFileSync(executable.command, ['--version'], { cwd: repo, encoding: 'utf8' }).trim().split('\n')[0];
  // The labelled set is the independent answer key: written from the
  // repository's own syntax (labels/generate.py, python ast), never from the
  // output this run measures. Refuse a label file for a different checkout.
  const labels = args.labels ? JSON.parse(readFileSync(resolve(args.labels), 'utf8')) : null;
  if (labels?.commit && !labels.commit.startsWith(commit) && !commit.startsWith(labels.commit.slice(0, 7))) {
    throw new Error(`labels are for ${labels.commit} but ${repo} is at ${commit}; re-run labels/generate.py`);
  }
  const fileSample = sample(files, args.samples, 0x5eed);
  const callPairs = [];
  if (!labels?.calls?.length) {
    for (const file of sample(files, Math.max(args.correctness, 10), 0xc0de)) {
      const symbol = firstSymbol(repo, file, executable);
      if (symbol) callPairs.push({ file, symbol });
    }
  }

  const result = {
    label: args.label,
    repo,
    commit,
    aletheore: version,
    node: process.version,
    platform: `${process.platform}-${process.arch}`,
    files: files.length,
    labels: labels ? args.labels : null,
    generatedAt: new Date().toISOString(),
    features: {},
  };

  // ---- cold start: a fresh server plus one dependents query, per trial
  const cold = [];
  for (let trial = 0; trial < args.cold; trial += 1) {
    const client = new McpClient({ command: executable.command, args: ['mcp'], repoPath: repo });
    const { ms } = await timed(async () => {
      await client.start();
      await client.callTool('aletheore_imported_by', { target: fileSample[trial % fileSample.length] });
    });
    cold.push(ms);
    client.dispose();
  }
  result.features.cold = { trials: cold.length, p50: percentile(cold, 50), p95: percentile(cold, 95), max: percentile(cold, 100) };

  // ---- warm latency and correctness over one long-lived server
  const client = new McpClient({ command: executable.command, args: ['mcp'], repoPath: repo });
  await client.start();

  const measure = async (name, queries, fn) => {
    const timings = [];
    const mismatches = [];
    const subsetViolations = [];
    const labelMismatches = [];
    let checked = 0;
    let capped = 0;
    let identical = 0;
    let labelChecked = 0;
    let labelMismatchCount = 0;
    let sharedFailures = 0;
    for (const query of queries) {
      let ms;
      let value;
      try {
        const run = await timed(() => fn(query));
        ms = run.ms;
        value = run.value;
      } catch (mcpError) {
        // A failure on both sides is a shared failure, not a correctness win:
        // it is counted on its own line instead of passing as "identical".
        let cliFailed = false;
        try {
          await query.compare(undefined);
        } catch {
          cliFailed = true;
        }
        if (cliFailed) {
          sharedFailures += 1;
        } else if (mismatches.length < 3) {
          mismatches.push({ query: query.id, mcpError: String(mcpError?.message || mcpError) });
        }
        continue;
      }
      timings.push(ms);
      if (query.compare) {
        checked += 1;
        const cli = await query.compare(value);
        if (cli.capped) {
          capped += 1;
        } else if (cli.equal) {
          identical += 1;
        } else if (mismatches.length < 3) {
          mismatches.push({ query: query.id, mcp: value, cli: cli.value });
        }
        if (cli.subset === false && subsetViolations.length < 3) {
          subsetViolations.push({ query: query.id, mcpOnly: cli.mcpOnly });
        }
        if (typeof cli.labelOk === 'boolean') {
          labelChecked += 1;
          if (!cli.labelOk) {
            labelMismatchCount += 1;
            if (labelMismatches.length < 3) {
              labelMismatches.push({ query: query.id, mcp: value, expected: query.expect });
            }
          }
        }
      }
    }
    result.features[name] = {
      queries: timings.length,
      failed: queries.length - timings.length,
      sharedFailures,
      p50: percentile(timings, 50),
      p95: percentile(timings, 95),
      max: percentile(timings, 100),
      correctness: checked > 0
        ? {
            checked,
            identical,
            mismatches: checked - identical - capped,
            capped,
            subsetViolations: subsetViolations.length,
            labelChecked,
            labelMismatches: labelMismatchCount,
            examples: mismatches,
            subsetExamples: subsetViolations,
            labelExamples: labelMismatches,
          }
        : { checked: 0, mismatches: 0 },
    };
    return timings;
  };

  // The MCP tool reports direct importers; `query imported-by` is the CLI's
  // closest equivalent, and in practice returns a transitive superset. Equality
  // is recorded as-is; `subset` records the thing that would be a bug - an MCP
  // answer naming a file the CLI does not know about.
  const dependentsQueries = (labels?.dependents?.length
    ? labels.dependents
    : fileSample.map((path) => ({ path }))
  ).map((entry) => ({
    id: entry.path,
    expect: entry.expect,
    compare: async (mcp) => {
      const cli = parseLoose(await runText(executable, ['query', 'imported-by', entry.path], { cwd: repo }));
      const cliList = Array.isArray(cli) ? cli : cli.dependents || [];
      const mcpSet = new Set(mcp || []);
      const cliSet = new Set(cliList);
      return {
        equal: sameList(mcp || [], cliList),
        subset: [...mcpSet].every((item) => cliSet.has(item)),
        mcpOnly: [...mcpSet].filter((item) => !cliSet.has(item)),
        labelOk: Array.isArray(entry.expect) ? sameList(mcp || [], entry.expect) : undefined,
        value: cliList,
      };
    },
  }));
  await measure('dependents', dependentsQueries, (q) => client.callTool('aletheore_imported_by', { target: q.id }));

  const callSource = labels?.calls?.length ? labels.calls : callPairs;
  const callQueries = callSource.slice(0, args.correctness).map((pair) => ({
    id: `${pair.file}:${pair.symbol}`,
    compare: async (mcp) => {
      const cli = parseLoose(await runText(executable, ['query', 'calls', pair.file, pair.symbol], { cwd: repo }));
      const cliEdges = [...(cli.callers || []), ...(cli.callees || [])];
      const mcpEdges = [...(mcp?.callers || []), ...(mcp?.callees || [])];
      // The server caps an edge list at 50 and can leave `truncated` false while
      // `total_callers` says more exist; that case is counted as `capped`, not
      // as an equality failure.
      const capped = (mcp?.total_callers || 0) > (mcp?.callers || []).length
        || (mcp?.total_callees || 0) > (mcp?.callees || []).length
        || mcp?.truncated === true;
      const mcpSet = new Set(mcpEdges.map(edgeKey));
      const cliSet = new Set(cliEdges.map(edgeKey));
      return {
        equal: sameList([...mcpSet], [...cliSet]),
        subset: [...mcpSet].every((edge) => cliSet.has(edge)),
        mcpOnly: [...mcpSet].filter((edge) => !cliSet.has(edge)),
        capped,
        value: cliEdges,
      };
    },
  }));
  await measure('calls', callQueries, (q) => {
    const [file, symbol] = q.id.split(':');
    return client.callTool('aletheore_calls', { file, symbol, direction: 'both' });
  });

  const secretQueries = fileSample.map((file) => ({
    id: file,
    compare: async (mcp) => {
      const cli = parseLoose(await runText(executable, ['query', 'secrets', file], { cwd: repo }));
      const list = Array.isArray(cli) ? cli : cli.findings || [];
      // Compared by identity and multiplicity: a different finding, or the
      // same finding a different number of times, is not equal.
      const mcpKeys = (mcp || []).map((finding) => secretKey(finding, repo));
      const cliKeys = list.map((finding) => secretKey(finding, repo));
      const mcpOnly = missingFrom(mcpKeys, cliKeys);
      return {
        equal: sameList(mcpKeys, cliKeys),
        subset: mcpOnly.length === 0,
        mcpOnly,
        value: list,
      };
    },
  }));
  await measure('secrets', secretQueries, (q) => client.callTool('aletheore_secrets', { target: q.id }));

  const analysis = await client.callTool('aletheore_static_analysis', {});
  const analysisCli = parseLoose(await runText(executable, ['query', 'static-analysis'], { cwd: repo }));
  result.features.staticAnalysis = {
    queries: 1,
    checked: 1,
    findings: (analysis.findings || []).length,
    skipped: (analysis.tools_skipped || []).length,
    equalToCli: (analysis.findings || []).length === (analysisCli.findings || []).length,
  };

  const testsTimings = [];
  for (const file of fileSample.slice(0, Math.min(20, fileSample.length))) {
    const { ms } = await timed(() => runJson(executable, ['tests-for', file, '--json'], { cwd: repo }));
    testsTimings.push(ms);
  }
  result.features.testsFor = {
    queries: testsTimings.length,
    p50: percentile(testsTimings, 50),
    p95: percentile(testsTimings, 95),
    max: percentile(testsTimings, 100),
    correctness: { checked: 0, mismatches: 0, note: 'the extension runs this command itself' },
  };

  const pid = client.processId;
  if (pid) {
    const rss = execFileSync('ps', ['-o', 'rss=', '-p', String(pid)], { encoding: 'utf8' }).trim();
    result.serverRssKb = Number(rss) || null;
    const graph = execFileSync('du', ['-sk', `${repo}/.aletheore`], { encoding: 'utf8' }).split('\t')[0];
    result.scanDirKb = Number(graph) || null;
  }
  client.dispose();

  if (args.check) {
    const violations = checkBudgets(result, JSON.parse(readFileSync(args.check, 'utf8')));
    result.budgetViolations = violations;
  }

  const out = args.out || resolve(here, 'results', `${args.label}.json`);
  mkdirSync(dirname(out), { recursive: true });
  writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);

  if (args.baseline) {
    const baselinePath = resolve(args.baseline);
    if (existsSync(baselinePath)) {
      result.regressionViolations = checkRegression(
        result,
        JSON.parse(readFileSync(baselinePath, 'utf8')),
        Number(args.maxRegression),
      );
    } else if (args.writeBaseline) {
      // The baseline belongs to the machine class that recorded it, so the
      // first run on a new runner writes it once instead of failing.
      mkdirSync(dirname(baselinePath), { recursive: true });
      writeFileSync(baselinePath, `${JSON.stringify(result, null, 2)}\n`);
      result.baselineWritten = baselinePath;
      result.regressionViolations = [];
    } else {
      result.baselineMissing = baselinePath;
      result.regressionViolations = [];
    }
    // The result written above predates the baseline fields; rewrite it so the
    // JSON in results/ explains what the run did.
    writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);
  }

  console.log(JSON.stringify(result, null, 2));
  const budgetsFailed = (result.budgetViolations || []).length > 0;
  const regressionFailed = (result.regressionViolations || []).length > 0;
  if (result.baselineMissing) {
    console.error(
      `NO BASELINE YET: ${result.baselineMissing} does not exist, so this run recorded nothing to compare against. `
        + 'Run once with --write-baseline and commit that file to arm the gate.',
    );
  }
  if (result.baselineWritten) {
    console.error(`BASELINE WRITTEN: ${result.baselineWritten}`);
  }
  if (budgetsFailed) for (const violation of result.budgetViolations) console.error(`BUDGET: ${violation}`);
  if (regressionFailed) for (const violation of result.regressionViolations) console.error(`REGRESSION: ${violation}`);
  if (budgetsFailed || regressionFailed) {
    process.exit(1);
  }
}

main().catch((error) => {
  console.error('BENCH FAILED:', error);
  process.exit(1);
});

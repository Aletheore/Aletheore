/**
 * Activation and memory in the real extension host.
 *
 * `activation.mjs` measures the bundle in plain Node with a `vscode` stub, and
 * says so. This launches VS Code itself through `@vscode/test-electron` and
 * calls `activate()` from inside the extension host, so the numbers cover the
 * real `vscode` API object, the real Electron Node runtime and the memory the
 * host process holds afterwards.
 *
 * To make activation measurable, the extension is loaded from a copy of
 * `vscode/package.json` with `activationEvents: []`: with `onStartupFinished`
 * the host activates it before the test suite starts, and `activate()` would
 * only return a promise that is already resolved. The compiled bundle is
 * symlinked, so the code measured is the code that ships. The copy is written
 * to `host/.build/`, which is ignored by git.
 *
 *   node benchmarks/vscode-extension/host/run.mjs --runs 3 \
 *     --out benchmarks/vscode-extension/results/host.json
 *
 * On a Linux runner this needs a display: `xvfb-run -a node .../run.mjs`.
 */
import { createRequire } from 'node:module';
import { existsSync, mkdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(here, '..', '..', '..');
const EXTENSION_DIR = resolve(REPO_ROOT, 'vscode');
const requireFromExtension = createRequire(resolve(EXTENSION_DIR, 'package.json'));

const round = (value) => Math.round(value * 100) / 100;

/** A bad command line, told apart from a failed run so the exit code can differ. */
class UsageError extends Error {
  constructor(message) {
    super(message);
    this.name = 'UsageError';
  }
}

function median(values) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? round(sorted[middle]) : round((sorted[middle - 1] + sorted[middle]) / 2);
}

/** Every flag the harness reads, and the key its value lands on. */
const FLAGS = {
  '--runs': 'runs',
  '--out': 'out',
  '--vscode-version': 'vscodeVersion',
  '--vscode-executable-path': 'vscodeExecutablePath',
};

export function parseArgs(argv) {
  const args = { runs: 1, vscodeVersion: 'stable' };
  for (let i = 0; i < argv.length; i += 1) {
    const [flag] = argv[i].split('=');
    // Stored under a key nothing reads, `--run 5` or `--runs=5 x` would leave
    // `runs` at 1 and record a one-run measurement. The name is checked first:
    // `--run=5` is a misspelt flag, and `--run 5` would not fix it.
    if (!Object.hasOwn(FLAGS, flag)) {
      throw new UsageError(`unknown flag ${argv[i]}; the flags are ${Object.keys(FLAGS).join(', ')}`);
    }
    if (argv[i] !== flag) {
      throw new UsageError(`${argv[i]}: pass the value as the next argument (${argv[i].replace('=', ' ')})`);
    }
    const value = argv[i + 1];
    // A flag at the end of the line, or followed by another flag, is a usage error.
    if (value === undefined || value.trim() === '' || value.startsWith('--')) {
      throw new UsageError(`${flag} needs a value`);
    }
    i += 1;
    args[FLAGS[flag]] = flag === '--runs' ? Number(value) : value;
  }
  // Checked before VS Code is launched: `--runs 0` and `--runs abc` would write
  // a file that reads like a measurement while nothing was measured.
  if (!Number.isInteger(args.runs) || args.runs < 1) {
    throw new UsageError(`--runs must be a whole number of at least 1 (got ${args.runs})`);
  }
  return args;
}

/**
 * A development extension whose manifest cannot auto-activate: same id, same
 * entry point, `activationEvents: []`. Only `out/` is linked; the bundle is
 * self-contained, so the copy needs no `node_modules`.
 */
export function prepareExtension(target = resolve(here, '.build', 'extension')) {
  const manifest = JSON.parse(readFileSync(resolve(EXTENSION_DIR, 'package.json'), 'utf8'));
  rmSync(target, { recursive: true, force: true });
  mkdirSync(target, { recursive: true });
  writeFileSync(
    resolve(target, 'package.json'),
    `${JSON.stringify({ ...manifest, activationEvents: [], main: './out/extension.js' }, null, 2)}\n`,
  );
  // A junction on Windows needs no Developer Mode or elevation; elsewhere a
  // directory symlink is the same link.
  symlinkSync(
    resolve(EXTENSION_DIR, 'out'),
    resolve(target, 'out'),
    process.platform === 'win32' ? 'junction' : 'dir',
  );
  return target;
}

/**
 * The folder VS Code opens. Generated rather than committed: the harness owns
 * its workspace, and a one-file folder is not worth a tracked directory.
 */
function prepareWorkspace() {
  const target = resolve(here, '.build', 'workspace');
  rmSync(target, { recursive: true, force: true });
  mkdirSync(target, { recursive: true });
  writeFileSync(
    resolve(target, 'sample.py'),
    'def greet(name: str) -> str:\n'
      + '    """Return a greeting, so the workspace has something `tests-for` could find."""\n'
      + '    return f"Hello, {name}!"\n',
  );
  return target;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!existsSync(resolve(EXTENSION_DIR, 'out', 'extension.js'))) {
    throw new Error('vscode/out/extension.js is missing; run `cd vscode && npm run compile` first');
  }
  const { runTests } = requireFromExtension('@vscode/test-electron');

  const extensionDevelopmentPath = prepareExtension();
  const extensionTestsPath = resolve(here, 'suite.cjs');
  const workspace = prepareWorkspace();
  const out = resolve(args.out ?? resolve(here, '..', 'results', 'host.json'));
  const runsDir = resolve(here, '.build', 'runs');
  mkdirSync(runsDir, { recursive: true });
  mkdirSync(dirname(out), { recursive: true });

  const launchArgs = [
    workspace,
    '--disable-gpu',
    '--skip-welcome',
    '--skip-release-notes',
    '--disable-workspace-trust',
  ];
  // Chromium's sandbox needs kernel privileges a container does not always
  // grant; the desktop case keeps it.
  if (process.env.CI) launchArgs.push('--no-sandbox');

  const runs = [];
  for (let index = 1; index <= args.runs; index += 1) {
    const runOut = resolve(runsDir, `run-${index}.json`);
    process.env.ALETHEORE_HOST_OUT = runOut;
    console.log(`host run ${index}/${args.runs} …`);
    await runTests({
      vscodeExecutablePath: args.vscodeExecutablePath,
      extensionDevelopmentPath,
      extensionTestsPath,
      extensionTestsEnv: { ALETHEORE_HOST_OUT: runOut },
      launchArgs,
      // `stable` unless pinned; a pinned build keeps the numbers comparable.
      version: args.vscodeVersion,
    });
    runs.push(JSON.parse(readFileSync(runOut, 'utf8')));
    if (runs[runs.length - 1].alreadyActiveAtStart) {
      throw new Error(
        'the extension was active before the suite started: activationEvents was not stripped, '
          + 'so activate() measured nothing. Check the manifest written to host/.build/extension.',
      );
    }
  }

  const result = {
    ...runs[runs.length - 1],
    runs: runs.length,
    activateMs: {
      p50: median(runs.map((run) => run.activateMs)),
      max: round(Math.max(...runs.map((run) => run.activateMs))),
    },
    hostRssMb: {
      p50: median(runs.map((run) => run.hostRssMb)),
      max: round(Math.max(...runs.map((run) => run.hostRssMb))),
    },
    hostHeapUsedMb: {
      p50: median(runs.map((run) => run.hostHeapUsedMb.after)),
      max: round(Math.max(...runs.map((run) => run.hostHeapUsedMb.after))),
    },
    hostUptimeMs: {
      p50: median(runs.map((run) => run.hostUptimeMs)),
      max: Math.max(...runs.map((run) => run.hostUptimeMs)),
    },
    samples: runs,
    note: 'real extension host (@vscode/test-electron); activation forced by activating an extension with activationEvents: []',
    generatedAt: new Date().toISOString(),
  };
  writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);
  console.log(JSON.stringify({ ...result, samples: undefined }, null, 2));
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
    console.error('HOST HARNESS FAILED:', error);
    // 2 is a bad command line, 1 is a run that could not produce a measurement.
    process.exit(error.name === 'UsageError' ? 2 : 1);
  });
}

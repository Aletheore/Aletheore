/**
 * What the extension costs before it does anything: bundle load, `activate()`,
 * and the memory the process holds afterwards.
 *
 * This is a stand-in for the extension host, not the host itself: the bundle is
 * loaded in plain Node with a minimal `vscode` stub, so the numbers cover the
 * extension's own code and imports — not VS Code's editor model. It is
 * repeatable and runs in CI, which the real host does not.
 *
 *   node benchmarks/vscode-extension/activation.mjs [--out results/activation.json] [--runs 5]
 */
import Module from 'node:module';
import { createRequire } from 'node:module';
import { mkdirSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { performance } from 'node:perf_hooks';

const here = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(here, '..', '..');
const require = createRequire(import.meta.url);

class UsageError extends Error {
  constructor(message) {
    super(message);
    this.name = 'UsageError';
  }
}

const FLAGS = {
  '--runs': 'runs',
  '--out': 'out',
};

export function parseArgs(argv) {
  const args = { runs: 5 };
  for (let i = 0; i < argv.length; i += 1) {
    const [flag] = argv[i].split('=');
    if (!Object.hasOwn(FLAGS, flag)) {
      throw new UsageError(`unknown flag ${argv[i]}; the flags are ${Object.keys(FLAGS).join(', ')}`);
    }
    if (argv[i] !== flag) {
      throw new UsageError(`${argv[i]}: pass the value as the next argument (${argv[i].replace('=', ' ')})`);
    }
    const value = argv[i + 1];
    if (value === undefined || value.trim() === '' || value.startsWith('--')) {
      throw new UsageError(`${flag} needs a value`);
    }
    i += 1;
    args[FLAGS[flag]] = flag === '--runs' ? Number(value) : value;
  }
  if (!Number.isInteger(args.runs) || args.runs < 1) {
    throw new UsageError(`--runs must be a whole number of at least 1 (got ${args.runs})`);
  }
  return args;
}

/** The smallest surface `activate()` touches. */
function stubVscode() {
  const disposable = { dispose() {} };
  const channel = { appendLine() {}, show() {}, dispose() {} };
  const collection = { set() {}, dispose() {} };
  return {
    window: {
      createOutputChannel: () => channel,
      activeTextEditor: undefined,
      onDidChangeActiveTextEditor: () => disposable,
      showInformationMessage: async () => undefined,
      showErrorMessage: async () => undefined,
      withProgress: async (_options, task) => task(),
    },
    languages: { createDiagnosticCollection: () => collection },
    commands: { registerCommand: () => disposable, executeCommand: async () => undefined },
    workspace: {
      isTrusted: true,
      getConfiguration: () => ({ get: (_key, fallback) => fallback }),
      onDidSaveTextDocument: () => disposable,
      onDidChangeWorkspaceFolders: () => disposable,
      getWorkspaceFolder: () => undefined,
      textDocuments: [],
    },
    Uri: { file: (path) => ({ fsPath: path, scheme: 'file', toString: () => `file://${path}` }), parse: (value) => ({ value }) },
    Range: class {},
    Position: class {},
    Diagnostic: class {},
    DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },
    ProgressLocation: { Notification: 15 },
    env: { openExternal: async () => true },
  };
}

function measureOnce() {
  const stub = stubVscode();
  const load = Module._load;
  Module._load = function patched(request, parent, isMain) {
    if (request === 'vscode') {
      return stub;
    }
    return load.call(this, request, parent, isMain);
  };
  try {
    // A fresh module registry per run, so `require` measures the real load and
    // not a cache hit.
    for (const key of Object.keys(require.cache)) {
      if (key.startsWith(resolve(REPO_ROOT, 'vscode', 'out'))) {
        delete require.cache[key];
      }
    }
    const heapBefore = process.memoryUsage().heapUsed;
    const loadedAt = performance.now();
    const extension = require(resolve(REPO_ROOT, 'vscode/out/extension.js'));
    const loadMs = performance.now() - loadedAt;
    const context = { subscriptions: [] };
    const activatedAt = performance.now();
    extension.activate(context);
    const activateMs = performance.now() - activatedAt;
    const heapAfter = process.memoryUsage().heapUsed;
    extension.deactivate();
    return {
      loadMs: round(loadMs),
      activateMs: round(activateMs),
      heapDeltaKb: Math.round((heapAfter - heapBefore) / 1024),
      subscriptions: context.subscriptions.length,
    };
  } finally {
    Module._load = load;
  }
}

const round = (value) => Math.round(value * 100) / 100;

function percentile(values, p) {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1));
  return round(sorted[index]);
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const runs = [];
  for (let i = 0; i < args.runs; i += 1) {
    runs.push(measureOnce());
  }
  const result = {
    node: process.version,
    platform: `${process.platform}-${process.arch}`,
    runs: runs.length,
    // `load` is the bundle require; `activate` is the extension's own startup
    // work (commands, listeners, the first `maybeScanOnOpen`).
    loadMs: { p50: percentile(runs.map((run) => run.loadMs), 50), max: percentile(runs.map((run) => run.loadMs), 100) },
    activateMs: {
      p50: percentile(runs.map((run) => run.activateMs), 50),
      max: percentile(runs.map((run) => run.activateMs), 100),
    },
    heapDeltaKb: {
      p50: percentile(runs.map((run) => run.heapDeltaKb), 50),
      max: percentile(runs.map((run) => run.heapDeltaKb), 100),
    },
    subscriptions: runs[runs.length - 1]?.subscriptions ?? null,
    generatedAt: new Date().toISOString(),
    note: 'plain Node with a vscode stub; not the extension host',
  };
  const out = args.out ? resolve(args.out) : null;
  if (out) {
    mkdirSync(dirname(out), { recursive: true });
    writeFileSync(out, `${JSON.stringify(result, null, 2)}\n`);
  }
  console.log(JSON.stringify(result, null, 2));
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
    console.error('ACTIVATION BENCH FAILED:', error);
    process.exit(error?.name === 'UsageError' ? 2 : 1);
  }
}

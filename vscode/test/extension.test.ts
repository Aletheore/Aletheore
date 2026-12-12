/**
 * `tests-for` is a 400-600 ms subprocess, so its command runs inside a status-bar
 * progress indicator. This drives the real `activate()` against a stub `vscode`
 * module and a stub CLI (neither exists outside the extension host) and asserts
 * what the user sees: one indicator naming the file, one CLI call inside it, the
 * answer in the output channel, and nothing at all without an open editor.
 */
import assert from "node:assert/strict";
import { test } from "node:test";

interface ProgressOptions {
  location: number;
  title: string;
}
const calls = {
  progress: [] as ProgressOptions[],
  commands: {} as Record<string, () => Promise<void>>,
  output: [] as string[], information: [] as string[], errors: [] as string[],
  cli: [] as Array<{ args: string[]; cwd: string }>,
};

const folder = { uri: { fsPath: "/repo", scheme: "file" }, name: "repo", index: 0 };
const uri = { fsPath: "/repo/src/app.py", scheme: "file" };
const disposable = (): { dispose(): void } => ({ dispose() {} });
const editor = {
  document: { uri, getText: (): string => "def main():\n    pass\n", getWordRangeAtPosition: () => undefined },
  selection: { active: { line: 0, character: 4 } },
};

/** What `window.activeTextEditor` answers; a test may empty it. */
const windowState: { activeTextEditor: typeof editor | undefined } = { activeTextEditor: editor };

const vscodeStub = {
  ProgressLocation: { SourceControl: 1, Window: 10, Notification: 15 },
  DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2, Hint: 3 },
  Range: class {
    constructor(readonly start: unknown, readonly end: unknown) {}
  },
  Position: class {
    constructor(readonly line: number, readonly character: number) {}
  },
  Uri: { file: (fsPath: string) => ({ fsPath, scheme: "file" }) },
  commands: {
    registerCommand: (id: string, handler: () => Promise<void>) => {
      calls.commands[id] = handler;
      return disposable();
    },
    executeCommand: async (): Promise<unknown[]> => [],
  },
  languages: {
    createDiagnosticCollection: () => ({
      set: () => {},
      delete: () => {},
      clear: () => {},
      dispose: () => {},
    }),
  },
  window: {
    createOutputChannel: () => ({ appendLine: (line: string) => calls.output.push(line), append: () => {}, clear: () => {}, show: () => {}, dispose: () => {} }),
    showInformationMessage: async (message: string): Promise<void> => {
      calls.information.push(message);
    },
    showErrorMessage: async (message: string): Promise<void> => {
      calls.errors.push(message);
    },
    withProgress: async (options: ProgressOptions, task: () => Promise<unknown>): Promise<unknown> => {
      calls.progress.push(options);
      return task();
    },
    get activeTextEditor(): typeof editor | undefined {
      return windowState.activeTextEditor;
    },
    onDidChangeActiveTextEditor: disposable,
  },
  workspace: {
    isTrusted: true,
    workspaceFolders: [folder],
    getWorkspaceFolder: () => folder,
    getConfiguration: () => ({ get: (_key: string, fallback?: unknown) => fallback }),
    onDidSaveTextDocument: disposable,
    onDidChangeWorkspaceFolders: disposable,
    openTextDocument: async (): Promise<unknown> => ({}),
  },
};

const cliStub = {
  AletheoreCliError: class AletheoreCliError extends Error {},
  UntrustedWorkspaceError: class UntrustedWorkspaceError extends Error {},
  resolveExecutable: (): { command: string; args: string[] } => ({ command: "aletheore", args: [] }),
  runJson: async <T>(_executable: unknown, args: string[], options: { cwd: string }): Promise<T> => {
    calls.cli.push({ args, cwd: options.cwd });
    return { target: "src/app.py", likely: ["tests/test_app.py"], signals: { direct_imports: 1, naming: 0 } } as T;
  },
  runText: async (): Promise<string> => "",
};

const nodeModule = require("node:module") as {
  _load: (request: string, parent: unknown, isMain: boolean) => unknown;
};
const originalLoad = nodeModule._load;
nodeModule._load = function (request: string, parent: unknown, isMain: boolean): unknown {
  if (request === "vscode") {
    return vscodeStub;
  }
  if (request === "./cli") {
    return cliStub;
  }
  return originalLoad.call(this, request, parent, isMain);
};

const extension = require("../src/extension") as {
  activate: (context: { subscriptions: unknown[] }) => void;
  deactivate: () => void;
};

/** A fresh activation per test, with the recorded calls emptied. */
function start(): void {
  calls.progress.length = 0;
  calls.output.length = 0;
  calls.information.length = 0;
  calls.errors.length = 0;
  calls.cli.length = 0;
  calls.commands = {};
  windowState.activeTextEditor = editor;
  extension.activate({ subscriptions: [] });
}

test("showTests wraps the CLI call in a status-bar progress indicator", async () => {
  start();
  const run = calls.commands["aletheore.showTests"];
  assert.ok(run, "the tests-for command is registered");
  await run();

  assert.deepEqual(calls.progress, [
    { location: 10, title: "Aletheore: finding tests for src/app.py" },
  ]);
  assert.deepEqual(calls.cli, [{ args: ["tests-for", "src/app.py", "--json"], cwd: "/repo" }]);
  assert.match(calls.output.join("\n"), /— Tests/);
  assert.match(calls.output.join("\n"), /Tests for src\/app\.py/);
  assert.match(calls.output.join("\n"), /Likely: tests\/test_app\.py/);
});

test("with no editor open the command explains and starts nothing", async () => {
  start();
  windowState.activeTextEditor = undefined;
  await calls.commands["aletheore.showTests"]();

  assert.deepEqual(calls.progress, [], "no indicator without work to show");
  assert.deepEqual(calls.cli, [], "no subprocess without a target");
  assert.match(calls.information.join("\n"), /Open a file inside a workspace folder first/);
});

test("a failing CLI is reported, and the indicator does not swallow the error", async () => {
  start();
  calls.cli.length = 0;
  const failure = new cliStub.AletheoreCliError("aletheore exited 1: no scan");
  const runJson = cliStub.runJson;
  cliStub.runJson = async () => {
    throw failure;
  };

  try {
    await calls.commands["aletheore.showTests"]();
  } finally {
    cliStub.runJson = runJson;
  }

  assert.equal(calls.progress.length, 1, "the indicator still ran");
  assert.deepEqual(calls.errors, ["Aletheore: aletheore exited 1: no scan"]);
});

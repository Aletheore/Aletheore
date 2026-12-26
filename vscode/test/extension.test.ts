/**
 * `tests-for` is a 400-600 ms subprocess, so its command runs inside a status-bar
 * progress indicator. This drives the real `activate()` against a stub `vscode`
 * module and a stub CLI (neither exists outside the extension host) and asserts
 * what the user sees: one indicator naming the file, one CLI call inside it, the
 * answer in the output channel, and nothing at all without an open editor.
 */
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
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
  mcp: [] as Array<{ name: string; args: Record<string, unknown> }>,
};

const folder = { uri: { fsPath: "/repo", scheme: "file" }, name: "repo", index: 0 };
const uri = { fsPath: "/repo/src/app.py", scheme: "file" };
const disposable = (): { dispose(): void } => ({ dispose() {} });
const editor = {
  document: { uri, getText: (): string => "def main():\n    pass\n", getWordRangeAtPosition: (): unknown => undefined },
  selection: { active: { line: 0, character: 4 } },
};

/** What `window.activeTextEditor` and `workspace.getWorkspaceFolder` answer; a test may override them. */
const windowState: { activeTextEditor: typeof editor | undefined; folder: typeof folder } = {
  activeTextEditor: editor,
  folder,
};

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
    getWorkspaceFolder: () => windowState.folder,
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

const realMcp = require("../src/mcp") as typeof import("../src/mcp");
const mcpStub = {
  callTool: async <T>(name: string, args: Record<string, unknown>): Promise<T> => {
    calls.mcp.push({ name, args });
    return {} as T;
  },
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
  if (request === "./mcp") {
    return {
      ...realMcp,
      McpClient: class FakeMcpClient {
        alive = true;
        async start(): Promise<void> {}
        dispose(): void {
          this.alive = false;
        }
        async callTool<T>(name: string, args: Record<string, unknown>): Promise<T> {
          return mcpStub.callTool<T>(name, args);
        }
      },
    };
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
  calls.mcp.length = 0;
  calls.commands = {};
  windowState.activeTextEditor = editor;
  windowState.folder = folder;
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

test("showUsages wraps the CLI call in a status-bar progress indicator", async () => {
  const tmpRepo = fs.mkdtempSync(path.join(os.tmpdir(), "aletheore-vscode-usages-"));
  fs.mkdirSync(path.join(tmpRepo, ".aletheore"));
  fs.writeFileSync(path.join(tmpRepo, ".aletheore", "air.json"), "{}");
  const runJson = cliStub.runJson;
  const origGetText = editor.document.getText;
  const origWordRange = editor.document.getWordRangeAtPosition;
  const origUri = editor.document.uri;
  try {
    start();
    windowState.folder = { uri: { fsPath: tmpRepo, scheme: "file" }, name: "tmp", index: 0 };
    editor.document.uri = { fsPath: path.join(tmpRepo, "src", "app.py"), scheme: "file" };
    editor.document.getWordRangeAtPosition = () => ({ start: 0, end: 4 });
    editor.document.getText = () => "main";
    cliStub.runJson = async <T>(_executable: unknown, args: string[], options: { cwd: string }): Promise<T> => {
      calls.cli.push({ args, cwd: options.cwd });
      return {
        symbol: "main",
        definitions: [{ path: "src/app.py", line: 1, kind: "function" }],
        groups: [
          {
            definition: { path: "src/app.py", line: 1, kind: "function" },
            call_graph: "ok",
            resolved: [{ path: "src/cli.py", line: 9, text: "main()", caller: "run", confidence: "resolved" }],
            resolved_total: 1,
            references: [],
            references_total: 0,
          },
        ],
        remainder: { hits: [], total: 0 },
        coverage: { call_graph: { used: true } },
      } as T;
    };

    const run = calls.commands["aletheore.showUsages"];
    assert.ok(run, "the usages command is registered");
    await run();

    assert.deepEqual(calls.progress, [{ location: 10, title: "Aletheore: finding usages of main" }]);
    assert.deepEqual(calls.cli, [{ args: ["usages", "main", "--json"], cwd: tmpRepo }]);
    const text = calls.output.join("\n");
    assert.match(text, /— Usages of main/);
    assert.match(text, /Resolved calls \(1\):/);
    assert.match(text, /src\/cli\.py:9: main\(\) in run \[resolved\]/);
  } finally {
    cliStub.runJson = runJson;
    editor.document.getText = origGetText;
    editor.document.getWordRangeAtPosition = origWordRange;
    editor.document.uri = origUri;
    fs.rmSync(tmpRepo, { recursive: true, force: true });
  }
});

test("showUsages explains when the cursor is not on a symbol or the repo has no scan", async () => {
  start();
  const origGetText = editor.document.getText;
  const origWordRange = editor.document.getWordRangeAtPosition;
  try {
    editor.document.getWordRangeAtPosition = () => undefined;
    editor.document.getText = () => "";
    await calls.commands["aletheore.showUsages"]();
    assert.deepEqual(calls.cli, []);
    assert.match(calls.information.join("\n"), /Place the cursor on a function, method or class/);

    calls.information.length = 0;
    editor.document.getWordRangeAtPosition = () => ({ start: 0, end: 4 });
    editor.document.getText = () => "main";
    await calls.commands["aletheore.showUsages"]();
    assert.deepEqual(calls.cli, []);
    assert.match(calls.information.join("\n"), /No Aletheore scan for this repository yet/);
  } finally {
    editor.document.getText = origGetText;
    editor.document.getWordRangeAtPosition = origWordRange;
  }
});

test("explainSymbol calls aletheore_explain and writes the formatted explanation", async () => {
  start();
  const origCallTool = mcpStub.callTool;
  const origGetText = editor.document.getText;
  const origWordRange = editor.document.getWordRangeAtPosition;
  try {
    editor.document.getWordRangeAtPosition = () => ({ start: 0, end: 4 });
    editor.document.getText = () => "main";
    mcpStub.callTool = async <T>(name: string, args: Record<string, unknown>): Promise<T> => {
      calls.mcp.push({ name, args });
      return {
        symbol: { id: "src/app.py::main", kind: "function", path: "src/app.py", start_line: 1, end_line: 2, public: true },
        callers: { total: 1, by_confidence: { resolved: 1 }, rows: [{ id: "src/cli.py::run", confidence: "resolved", line: 9 }], left_out: 0 },
        callees: { total: 0, by_confidence: {}, rows: [], left_out: 0 },
        tests: ["tests/test_app.py"],
        signals: null,
        facts: { total: 0, rows: [], left_out: 0 },
        note: null,
      } as T;
    };

    const run = calls.commands["aletheore.explainSymbol"];
    assert.ok(run, "the explain command is registered");
    await run();

    assert.deepEqual(calls.mcp, [{ name: "aletheore_explain", args: { symbol: "src/app.py:main" } }]);
    const text = calls.output.join("\n");
    assert.match(text, /— Explain main/);
    assert.match(text, /src\/app\.py::main \(function, src\/app\.py:1-2, public\)/);
    assert.match(text, /Callers \(1: 1 resolved\):/);
    assert.match(text, /Tests reaching it \(1\): tests\/test_app\.py/);
  } finally {
    mcpStub.callTool = origCallTool;
    editor.document.getText = origGetText;
    editor.document.getWordRangeAtPosition = origWordRange;
  }
});

test("explainSymbol falls back to unscoped symbol on miss and turns no_index into a readable message", async () => {
  start();
  const origCallTool = mcpStub.callTool;
  const origGetText = editor.document.getText;
  const origWordRange = editor.document.getWordRangeAtPosition;
  try {
    editor.document.getWordRangeAtPosition = () => undefined;
    editor.document.getText = () => "";
    await calls.commands["aletheore.explainSymbol"]();
    assert.deepEqual(calls.mcp, []);
    assert.match(calls.information.join("\n"), /Place the cursor on a function, method or class/);

    calls.information.length = 0;
    editor.document.getWordRangeAtPosition = () => ({ start: 0, end: 6 });
    editor.document.getText = () => "helper";
    mcpStub.callTool = async <T>(name: string, args: Record<string, unknown>): Promise<T> => {
      calls.mcp.push({ name, args });
      if (args.symbol === "src/app.py:helper") {
        throw new realMcp.McpToolError("no symbol matches 'src/app.py:helper'");
      }
      return {
        symbol: { id: "src/util.py::helper", kind: "function", path: "src/util.py", start_line: 3, end_line: 6, public: true },
        callers: { total: 0, by_confidence: {}, rows: [], left_out: 0 },
        callees: { total: 0, by_confidence: {}, rows: [], left_out: 0 },
        tests: [],
        signals: null,
        facts: { total: 0, rows: [], left_out: 0 },
        note: null,
      } as T;
    };
    await calls.commands["aletheore.explainSymbol"]();
    assert.deepEqual(calls.mcp, [
      { name: "aletheore_explain", args: { symbol: "src/app.py:helper" } },
      { name: "aletheore_explain", args: { symbol: "helper" } },
    ]);
    assert.match(calls.output.join("\n"), /src\/util\.py::helper/);

    calls.mcp.length = 0;
    mcpStub.callTool = async () => {
      throw new realMcp.McpToolError("no code graph index; ask the user/operator to run 'aletheore scan /repo'", realMcp.NO_INDEX_ERROR_CODE);
    };
    await calls.commands["aletheore.explainSymbol"]();
    assert.deepEqual(calls.errors, []);
    assert.match(calls.information.join("\n"), /No Aletheore code graph index for this repository yet/);
  } finally {
    mcpStub.callTool = origCallTool;
    editor.document.getText = origGetText;
    editor.document.getWordRangeAtPosition = origWordRange;
  }
});

test("showFacts wraps CLI facts --json in progress indicator and handles unscanned repos", async () => {
  start();
  const run = calls.commands["aletheore.showFacts"];
  assert.ok(run, "the showFacts command is registered");

  await run();
  assert.deepEqual(calls.cli, []);
  assert.match(calls.information.join("\n"), /No Aletheore scan for this repository yet/);

  calls.information.length = 0;
  calls.output.length = 0;
  const tmpRepo = fs.mkdtempSync(path.join(os.tmpdir(), "aletheore-facts-test-"));
  const origRunJson = cliStub.runJson;
  const origUri = editor.document.uri;
  const origFolder = windowState.folder;
  try {
    fs.mkdirSync(path.join(tmpRepo, ".aletheore"));
    fs.writeFileSync(path.join(tmpRepo, ".aletheore", "air.json"), "{}");
    windowState.folder = { uri: { fsPath: tmpRepo, scheme: "file" }, name: "tmp", index: 0 };
    editor.document.uri = { fsPath: path.join(tmpRepo, "src", "app.py"), scheme: "file" };
    cliStub.runJson = async <T>(_executable: unknown, args: string[], options: { cwd: string }): Promise<T> => {
      calls.cli.push({ args, cwd: options.cwd });
      return [
        {
          file: "src/app.py",
          qualified_name: "main",
          start_line: 1,
          end_line: 4,
          signature: "def main() -> int",
          calls: [{ line: 2, callee_text: "run", args_text: "", confidence: "resolved" }],
        },
      ] as T;
    };

    await run();

    assert.deepEqual(calls.progress, [{ location: 10, title: "Aletheore: loading function facts for src/app.py" }]);
    assert.deepEqual(calls.cli, [{ args: ["facts", "src/app.py", "--json"], cwd: tmpRepo }]);
    const text = calls.output.join("\n");
    assert.match(text, /— Function facts \(src\/app\.py\)/);
    assert.match(text, /main \(src\/app\.py:1-4\)/);
    assert.match(text, /L2: run\(\) \[resolved\]/);

    calls.output.length = 0;
    calls.errors.length = 0;
    cliStub.runJson = async () => {
      throw new cliStub.AletheoreCliError("no facts for src/app.py");
    };
    await run();
    assert.deepEqual(calls.errors, []);
    assert.match(calls.output.join("\n"), /No function facts extracted for this file\./);

    calls.errors.length = 0;
    cliStub.runJson = async () => {
      throw new cliStub.AletheoreCliError("aletheore does not have the `facts` command — update Aletheore (pip install -U aletheore).");
    };
    await run();
    assert.match(calls.errors.join("\n"), /update Aletheore/i);
  } finally {
    cliStub.runJson = origRunJson;
    editor.document.uri = origUri;
    windowState.folder = origFolder;
    fs.rmSync(tmpRepo, { recursive: true, force: true });
  }
});

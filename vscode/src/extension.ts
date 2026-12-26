/**
 * Extension entry point: commands, the Problems panel, and the one rule the
 * issue makes explicit — never scan on open unless the user allowed it.
 */
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as vscode from 'vscode';
import { AletheoreCliError, Executable, resolveExecutable, runJson, runText, UntrustedWorkspaceError } from './cli';
import {
  AletheoreNotFoundError,
  isNoIndexToolError,
  isNoScanToolError,
  McpClient,
  McpClientPool,
  McpToolError,
  McpTransportError,
} from './mcp';
import { readCliPreference, reportCrash } from './crash';
import * as model from './model';

let output: vscode.OutputChannel;
let diagnostics: vscode.DiagnosticCollection;
let extensionVersion = 'unknown';
const clients = new McpClientPool<McpClient>((repoPath) => {
  const executable = resolveExecutable(repoPath, configuredExecutable(), { trusted: vscode.workspace.isTrusted });
  return new McpClient({ command: executable.command, args: [...executable.args, 'mcp'], repoPath });
});

interface Target {
  folder: vscode.WorkspaceFolder;
  repoPath: string;
  file: string;
  relPath: string;
}

export function activate(context: vscode.ExtensionContext): void {
  extensionVersion = String(context.extension?.packageJSON?.version ?? 'unknown');
  output = vscode.window.createOutputChannel('Aletheore');
  diagnostics = vscode.languages.createDiagnosticCollection('aletheore');
  context.subscriptions.push(
    output,
    diagnostics,
    { dispose: () => clients.disposeAll() },
    vscode.workspace.onDidChangeWorkspaceFolders((event) => {
      for (const folder of event.removed) {
        clients.drop(folder.uri.fsPath);
      }
    }),
  );

  const register = (id: string, handler: (target: Target) => Promise<void>) =>
    context.subscriptions.push(
      vscode.commands.registerCommand(id, async () => {
        const target = activeTarget();
        if (!target) {
          void vscode.window.showInformationMessage('Open a file inside a workspace folder first.');
          return;
        }
        try {
          await handler(target);
        } catch (error) {
          await report(error, target);
        }
      }),
    );

  register('aletheore.showDependents', async (target) => {
    const dependents = await tool<string[]>(target, 'aletheore_imported_by', { target: target.relPath });
    show('Dependents', model.formatDependents(dependents));
  });

  register('aletheore.showBlastRadius', async (target) => {
    const payload = await tool<model.BlastRadiusPayload>(target, 'aletheore_get_blast_radius', {
      target: target.relPath,
    });
    show('Blast radius', model.formatBlastRadius(payload));
  });

  // `tests-for` is a 400-600 ms subprocess (see the benchmark's results), so the
  // command shows a status-bar spinner instead of looking dead until it lands.
  // `ProgressLocation.Window` is the status bar: nothing to dismiss, no dialog
  // for a command the user asked for.
  register('aletheore.showTests', async (target) => {
    const executable = executableFor(target);
    const payload = await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Window,
        title: `Aletheore: finding tests for ${target.relPath}`,
      },
      () => runJson<model.TestsForPayload>(executable, ['tests-for', target.relPath, '--json'], {
        cwd: target.repoPath,
      }),
    );
    show('Tests', model.formatTestsFor(payload));
  });

  register('aletheore.showFacts', async (target) => {
    if (!hasScan(target.repoPath)) {
      throw new NoScanError();
    }
    const executable = executableFor(target);
    let payload: model.FunctionFactItem[] = [];
    try {
      payload = await vscode.window.withProgress(
        {
          location: vscode.ProgressLocation.Window,
          title: `Aletheore: loading function facts for ${target.relPath}`,
        },
        () => runJson<model.FunctionFactItem[]>(executable, ['facts', target.relPath, '--json'], {
          cwd: target.repoPath,
        }),
      );
    } catch (error) {
      // A scanned file with no extracted functions makes `aletheore facts` exit 1
      // with `no facts for <file>`; treat that as empty rather than an error.
      if (!(error instanceof AletheoreCliError && error.message.startsWith('no facts for '))) {
        throw error;
      }
    }
    show(`Function facts (${target.relPath})`, model.formatFacts(payload));
  });

  register('aletheore.showCallers', (target) => showCalls(target, 'callers'));
  register('aletheore.showCallees', (target) => showCalls(target, 'callees'));
  register('aletheore.explainSymbol', (target) => explainSymbol(target));
  register('aletheore.showUsages', async (target) => {
    const symbol = await symbolAtCursor();
    if (!symbol) {
      void vscode.window.showInformationMessage(
        'Place the cursor on a function, method or class to ask Aletheore about its usages.',
      );
      return;
    }
    if (!hasScan(target.repoPath)) {
      throw new NoScanError();
    }
    const executable = executableFor(target);
    const payload = await vscode.window.withProgress(
      {
        location: vscode.ProgressLocation.Window,
        title: `Aletheore: finding usages of ${symbol}`,
      },
      () => runJson<model.UsagesPayload>(executable, ['usages', symbol, '--json'], {
        cwd: target.repoPath,
      }),
    );
    show(`Usages of ${symbol}`, model.formatUsages(payload));
  });
  register('aletheore.refreshFindings', async (target) => {
    await refreshFindings(target);
  });
  register('aletheore.scan', async (target) => {
    await scan(target);
    await refreshFindings(target);
  });

  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(async (document) => {
      const target = targetFor(document.uri);
      if (!target) {
        return;
      }
      // A save refreshes findings and nothing else: it never starts a scan, and
      // in a repository without a scan it does not spawn the server just to be
      // told there is none. That case gets the notice once per repository and
      // session, because a save is otherwise silent about an empty panel.
      const config = vscode.workspace.getConfiguration('aletheore');
      const state: model.SaveState = {
        findingsOnSave: config.get<boolean>('findingsOnSave', true),
        trusted: vscode.workspace.isTrusted,
        hasScan: hasScan(target.repoPath),
        scanInFlight: scans.has(target.repoPath),
      };
      if (!model.shouldRefreshOnSave(state)) {
        if (model.shouldShowNoScanOnSave(state, noScanNotified.has(target.repoPath))) {
          noScanNotified.add(target.repoPath);
          try {
            await report(new NoScanError(), target);
          } catch {
            // A notice that fails must not fail the save either.
          }
        }
        return;
      }
      try {
        await refreshFindings(target);
      } catch {
        // Saving must never fail because a refresh did: the Problems panel
        // simply keeps what it had.
      }
    }),
  );

  // The scan-on-open rule: only with the setting on, and only when no scan
  // exists yet. Without it, the first command reports "no scan yet" instead.
  // Checked for the file active at startup and for every editor opened or
  // switched to later, so a second workspace folder is covered too.
  maybeScanOnOpen(activeTarget());
  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor((editor) => {
      maybeScanOnOpen(editor ? targetFor(editor.document.uri) : undefined);
    }),
  );
}

/** Repositories a scan-on-open was already started for in this session. */
const scanOnOpenStarted = new Set<string>();

/** Repositories the no-scan notice was already shown for in this session. */
const noScanNotified = new Set<string>();

/**
 * One scan per repository at a time, shared by the scan command, scan-on-open
 * and the notice's "Scan now": a second request joins the running scan rather
 * than starting a rival one on the same `.aletheore` directory.
 */
const scans = new model.ScanTracker();

function maybeScanOnOpen(target: Target | undefined): void {
  if (!target || scanOnOpenStarted.has(target.repoPath)) {
    return;
  }
  if (!vscode.workspace.getConfiguration('aletheore').get<boolean>('scanOnOpen', false)) {
    return;
  }
  if (!vscode.workspace.isTrusted) {
    // Nothing runs in an untrusted workspace, a scan included; saying so on
    // every editor switch would be noise.
    return;
  }
  if (hasScan(target.repoPath)) {
    return;
  }
  // Once per repository per session: a failed scan is reported, not retried
  // on every editor switch.
  scanOnOpenStarted.add(target.repoPath);
  void scan(target)
    .then(() => {
      // The user may have switched files while the scan ran; refresh the one
      // they are looking at now if it lives in the same repository.
      const current = activeTarget();
      return refreshFindings(current?.repoPath === target.repoPath ? current : target);
    })
    .catch((error) => report(error, target));
}

export function deactivate(): void {
  clients.disposeAll();
}

function configuredExecutable(): string {
  return vscode.workspace.getConfiguration('aletheore').get<string>('executablePath', '');
}

/**
 * The CLI for a target. The trust rule lives in `resolveExecutable` so the node
 * tests cover it: in a workspace the user has not trusted, no executable is
 * resolved at all — not the configured binary and not the repository's `.venv`,
 * which is code from that repository.
 */
function executableFor(target: Target): Executable {
  return resolveExecutable(target.repoPath, configuredExecutable(), { trusted: vscode.workspace.isTrusted });
}

function activeTarget(): Target | undefined {
  const editor = vscode.window.activeTextEditor;
  return editor ? targetFor(editor.document.uri) : undefined;
}

function targetFor(uri: vscode.Uri): Target | undefined {
  if (uri.scheme !== 'file') {
    return undefined;
  }
  const folder = vscode.workspace.getWorkspaceFolder(uri);
  if (!folder) {
    return undefined;
  }
  return {
    folder,
    repoPath: folder.uri.fsPath,
    file: uri.fsPath,
    relPath: model.toRepoPath(uri.fsPath, folder.uri.fsPath),
  };
}

function hasScan(repoPath: string): boolean {
  return fs.existsSync(path.join(repoPath, '.aletheore', 'air.json'));
}

async function mcpFor(target: Target): Promise<McpClient> {
  return clients.get(target.repoPath);
}

async function tool<T>(target: Target, name: string, args: Record<string, unknown>): Promise<T> {
  const mcp = await mcpFor(target);
  try {
    return await mcp.callTool<T>(name, args);
  } catch (error) {
    if (error instanceof McpTransportError) {
      // The connection broke: replace this repository's client, but only if it
      // is still the pooled one, so a concurrent command's fresh client is left
      // alone.
      clients.drop(target.repoPath, mcp);
      throw error;
    }
    if (isNoScanToolError(error)) {
      // A tool that needs evidence on a repository without a scan is not a
      // crash: point at the scan command. The server is healthy, so the pooled
      // client and any concurrent requests on it are kept.
      throw new NoScanError();
    }
    if (isNoIndexToolError(error)) {
      // A tool that reads the code graph index without an index yet gets the
      // same scan prompt instead of a raw error or stack trace.
      throw new NoIndexError();
    }
    throw error;
  }
}

class NoScanError extends Error {
  constructor() {
    super(model.NO_SCAN_MESSAGE);
    this.name = 'NoScanError';
  }
}

class NoIndexError extends Error {
  constructor() {
    super(model.NO_INDEX_MESSAGE);
    this.name = 'NoIndexError';
  }
}

async function showCalls(target: Target, direction: 'callers' | 'callees'): Promise<void> {
  const symbol = await symbolAtCursor();
  if (!symbol) {
    void vscode.window.showInformationMessage(
      'Place the cursor on a function, method or class to ask Aletheore about its calls.',
    );
    return;
  }
  const payload = await tool<model.CallsPayload>(target, 'aletheore_calls', {
    file: target.relPath,
    symbol,
    direction,
  });
  show(direction === 'callers' ? `Callers of ${symbol}` : `Callees of ${symbol}`, model.formatCalls(payload, direction));
}

async function explainSymbol(target: Target): Promise<void> {
  const symbol = await symbolAtCursor();
  if (!symbol) {
    void vscode.window.showInformationMessage(
      'Place the cursor on a function, method or class to ask Aletheore to explain it.',
    );
    return;
  }
  const payload = await fetchExplain(target, symbol);
  show(`Explain ${symbol}`, model.formatExplain(payload));
}

async function fetchExplain(target: Target, symbol: string): Promise<model.ExplainPayload> {
  const scoped = !symbol.includes(':') && target.relPath ? `${target.relPath}:${symbol}` : symbol;
  try {
    return await tool<model.ExplainPayload>(target, 'aletheore_explain', { symbol: scoped });
  } catch (error) {
    // When the cursor is on a call to a symbol defined in another file, retry
    // without the current file prefix so the index can still resolve it.
    if (scoped !== symbol && error instanceof McpToolError && !(error instanceof McpTransportError)) {
      return tool<model.ExplainPayload>(target, 'aletheore_explain', { symbol });
    }
    throw error;
  }
}

/** `Class.method` for a method, the plain name for a top-level symbol. */
async function symbolAtCursor(): Promise<string | undefined> {
  const editor = vscode.window.activeTextEditor;
  if (!editor) {
    return undefined;
  }
  const position = editor.selection.active;
  const symbols = await vscode.commands.executeCommand<vscode.DocumentSymbol[]>(
    'vscode.executeDocumentSymbolProvider',
    editor.document.uri,
  );
  const found = findSymbol(symbols || [], position, '');
  if (found) {
    return found;
  }
  const word = editor.document.getText(editor.document.getWordRangeAtPosition(position) ?? new vscode.Range(position, position));
  return word || undefined;
}

function findSymbol(symbols: vscode.DocumentSymbol[], position: vscode.Position, prefix: string): string | undefined {
  for (const symbol of symbols) {
    const name = prefix ? `${prefix}.${symbol.name}` : symbol.name;
    if (symbol.range.contains(position)) {
      return findSymbol(symbol.children || [], position, name) ?? name;
    }
  }
  return undefined;
}

async function refreshFindings(target: Target): Promise<void> {
  const staticAnalysis = await tool<model.StaticAnalysisPayload>(target, 'aletheore_static_analysis', {});
  let secrets: model.SecretFinding[] = [];
  try {
    secrets = (await tool<model.SecretFinding[]>(target, 'aletheore_secrets', { target: target.relPath })) || [];
  } catch (error) {
    if (!(error instanceof NoScanError)) {
      throw error;
    }
  }
  const entries = model.diagnosticsFor(staticAnalysis, secrets, target.relPath, target.repoPath);
  const uri = vscode.Uri.file(target.file);
  const document = vscode.workspace.textDocuments.find((doc) => doc.uri.toString() === uri.toString());
  diagnostics.set(
    uri,
    entries.map((entry) => {
      const range = lineRange(document, entry.line, entry.column);
      const diagnostic = new vscode.Diagnostic(range, entry.message, toSeverity(entry.severity));
      diagnostic.source = entry.source;
      return diagnostic;
    }),
  );
  const note = model.skippedToolsNote(staticAnalysis);
  if (note) {
    output.appendLine(note);
  }
  output.appendLine(`Aletheore: ${entries.length} finding(s) for ${target.relPath}`);
  try {
    const airJsonMtime = fs.statSync(path.join(target.repoPath, '.aletheore', 'air.json')).mtimeMs;
    output.appendLine(
      model.scanFreshnessNote(
        target.relPath,
        fs.statSync(target.file).mtimeMs,
        scanStartFor(target.repoPath, airJsonMtime),
        airJsonMtime,
      ),
    );
  } catch {
    // The files can vanish between the refresh and the stat; the note is optional.
  }
}

/**
 * The whole of one line. With the document open, the range is clamped to its
 * real lines and ends at the line's last character; without it, the line's end
 * is unknown and the diagnostic covers only its first character.
 */
function lineRange(document: vscode.TextDocument | undefined, line: number, column: number): vscode.Range {
  if (!document || document.lineCount === 0) {
    return new vscode.Range(line, column, line, column + 1);
  }
  const clamped = Math.min(Math.max(0, line), document.lineCount - 1);
  const end = document.lineAt(clamped).range.end.character;
  return new vscode.Range(clamped, Math.min(column, end), clamped, end);
}

function toSeverity(severity: model.DiagnosticEntry['severity']): vscode.DiagnosticSeverity {
  switch (severity) {
    case 'error':
      return vscode.DiagnosticSeverity.Error;
    case 'info':
      return vscode.DiagnosticSeverity.Information;
    default:
      return vscode.DiagnosticSeverity.Warning;
  }
}

/**
 * When the last scan the extension ran in each repository began. Findings
 * describe the files as the scan read them, so a save made while it ran must
 * count as a change; `air.json` is only written at the end.
 */
const scanStartedAt = new Map<string, { startedAt: number; airJsonMtimeMs: number | undefined }>();

/**
 * The recorded start of the scan that wrote the current `air.json`, or
 * undefined when `air.json` has been rewritten since (a scan run outside the
 * extension, for example from the CLI), whose start is unknown.
 */
function scanStartFor(repoPath: string, airJsonMtimeMs: number): number | undefined {
  const recorded = scanStartedAt.get(repoPath);
  return recorded && recorded.airJsonMtimeMs === airJsonMtimeMs ? recorded.startedAt : undefined;
}

function scan(target: Target): Promise<void> {
  return scans.run(target.repoPath, async () => {
    const startedAt = Date.now();
    try {
      await runScan(target);
    } finally {
      // Also on failure: the CLI can write air.json and then fail a later
      // step, and attributing a start to an older air.json only errs towards
      // calling files stale.
      let airJsonMtimeMs: number | undefined;
      try {
        airJsonMtimeMs = fs.statSync(path.join(target.repoPath, '.aletheore', 'air.json')).mtimeMs;
      } catch {
        airJsonMtimeMs = undefined;
      }
      scanStartedAt.set(target.repoPath, { startedAt, airJsonMtimeMs });
    }
  });
}

async function runScan(target: Target): Promise<void> {
  const executable = executableFor(target);
  await vscode.window.withProgress(
    { location: vscode.ProgressLocation.Notification, title: 'Aletheore: scanning this repository', cancellable: false },
    async () => {
      const text = await runText(executable, ['scan', '.'], { cwd: target.repoPath });
      output.appendLine(`Aletheore scan finished: ${text.split('\n').filter(Boolean).length} output line(s)`);
    },
  );
}

function show(title: string, lines: string[]): void {
  output.appendLine(`— ${title}`);
  for (const line of lines) {
    output.appendLine(`  ${line}`);
  }
  output.show(true);
}

async function offerScan(message: string, target: Target): Promise<void> {
  const action = await vscode.window.showInformationMessage(message, 'Scan now');
  if (action === 'Scan now') {
    try {
      await scan(target);
      await refreshFindings(target);
    } catch (scanError) {
      await report(scanError, target);
    }
  }
}

async function report(error: unknown, target: Target): Promise<void> {
  if (error instanceof NoScanError) {
    // Told once per repository per session, whichever path noticed first: the
    // save handler should not repeat what a command already said.
    noScanNotified.add(target.repoPath);
    await offerScan(model.NO_SCAN_MESSAGE, target);
    return;
  }
  if (error instanceof NoIndexError) {
    await offerScan(model.NO_INDEX_MESSAGE, target);
    return;
  }
  if (error instanceof UntrustedWorkspaceError) {
    const action = await vscode.window.showErrorMessage(error.message, 'Manage Workspace Trust');
    if (action === 'Manage Workspace Trust') {
      await vscode.commands.executeCommand('workbench.trust.manage');
    }
    return;
  }
  if (error instanceof AletheoreNotFoundError) {
    const action = await vscode.window.showErrorMessage(
      model.missingCliMessage(error.message),
      'Open install page',
      'Set path',
    );
    if (action === 'Open install page') {
      await vscode.env.openExternal(vscode.Uri.parse('https://pypi.org/project/aletheore/'));
    } else if (action === 'Set path') {
      await vscode.commands.executeCommand('workbench.action.openSettings', 'aletheore.executablePath');
    }
    return;
  }
  if (error instanceof AletheoreCliError || error instanceof McpToolError) {
    void vscode.window.showErrorMessage(`Aletheore: ${error.message}`);
    return;
  }
  // Everything expected has returned above, so this is a bug in the extension.
  void reportCrash(
    error,
    { extension: extensionVersion, vscode: vscode.version },
    {
      telemetryEnabled: vscode.env.isTelemetryEnabled,
      setting: vscode.workspace.getConfiguration('aletheore').get<boolean>('crashReporting', true),
      env: process.env.ALETHEORE_CRASH_REPORTING,
      cliPreference: readCliPreference(),
    },
  );
  const message = error instanceof Error ? error.message : String(error);
  void vscode.window.showErrorMessage(`Aletheore: ${message}`);
}

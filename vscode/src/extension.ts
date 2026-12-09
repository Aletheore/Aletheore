/**
 * Extension entry point: commands, the Problems panel, and the one rule the
 * issue makes explicit — never scan on open unless the user allowed it.
 */
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as vscode from 'vscode';
import { AletheoreCliError, resolveExecutable, runJson, runText } from './cli';
import { AletheoreNotFoundError, McpClient, McpToolError } from './mcp';
import * as model from './model';

let output: vscode.OutputChannel;
let diagnostics: vscode.DiagnosticCollection;
let client: McpClient | undefined;
let clientRepo: string | undefined;

interface Target {
  folder: vscode.WorkspaceFolder;
  repoPath: string;
  file: string;
  relPath: string;
}

export function activate(context: vscode.ExtensionContext): void {
  output = vscode.window.createOutputChannel('Aletheore');
  diagnostics = vscode.languages.createDiagnosticCollection('aletheore');
  context.subscriptions.push(output, diagnostics, { dispose: () => disposeClient() });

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

  register('aletheore.showTests', async (target) => {
    const executable = resolveExecutable(target.repoPath, configuredExecutable());
    const payload = await runJson<model.TestsForPayload>(executable, ['tests-for', target.relPath, '--json'], {
      cwd: target.repoPath,
    });
    show('Tests', model.formatTestsFor(payload));
  });

  register('aletheore.showCallers', (target) => showCalls(target, 'callers'));
  register('aletheore.showCallees', (target) => showCalls(target, 'callees'));
  register('aletheore.refreshFindings', async (target) => {
    await refreshFindings(target);
  });
  register('aletheore.scan', async (target) => {
    await scan(target);
    await refreshFindings(target);
  });

  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(async (document) => {
      if (!vscode.workspace.getConfiguration('aletheore').get<boolean>('findingsOnSave', true)) {
        return;
      }
      const target = targetFor(document.uri);
      if (!target) {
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
  const active = activeTarget();
  if (active && vscode.workspace.getConfiguration('aletheore').get<boolean>('scanOnOpen', false)) {
    if (!hasScan(active.repoPath)) {
      void scan(active).catch((error) => report(error, active));
    }
  }
}

export function deactivate(): void {
  disposeClient();
}

function configuredExecutable(): string {
  return vscode.workspace.getConfiguration('aletheore').get<string>('executablePath', '');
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
  if (client && clientRepo === target.repoPath) {
    return client;
  }
  disposeClient();
  const executable = resolveExecutable(target.repoPath, configuredExecutable());
  client = new McpClient({ command: executable.command, args: [...executable.args, 'mcp'], repoPath: target.repoPath });
  clientRepo = target.repoPath;
  await client.start();
  return client;
}

function disposeClient(): void {
  client?.dispose();
  client = undefined;
  clientRepo = undefined;
}

async function tool<T>(target: Target, name: string, args: Record<string, unknown>): Promise<T> {
  const mcp = await mcpFor(target);
  try {
    return await mcp.callTool<T>(name, args);
  } catch (error) {
    if (error instanceof McpToolError) {
      // A tool that needs evidence on a repository without a scan is not a
      // crash: point at the scan command and keep the session usable.
      disposeClient();
      if (/evidence|scan/i.test(error.message)) {
        throw new NoScanError();
      }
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
  const entries = model.diagnosticsFor(staticAnalysis, secrets, target.relPath);
  diagnostics.set(
    vscode.Uri.file(target.file),
    entries.map((entry) => {
      const range = new vscode.Range(entry.line, entry.column, entry.line, Number.MAX_SAFE_INTEGER);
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

async function scan(target: Target): Promise<void> {
  const executable = resolveExecutable(target.repoPath, configuredExecutable());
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

async function report(error: unknown, target: Target): Promise<void> {
  if (error instanceof NoScanError) {
    const action = await vscode.window.showInformationMessage(model.NO_SCAN_MESSAGE, 'Scan now');
    if (action === 'Scan now') {
      try {
        await scan(target);
        await refreshFindings(target);
      } catch (scanError) {
        await report(scanError, target);
      }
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
  const message = error instanceof Error ? error.message : String(error);
  void vscode.window.showErrorMessage(`Aletheore: ${message}`);
}

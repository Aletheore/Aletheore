/**
 * The settings shape is the security boundary, not a detail: a cloned
 * repository ships its own `.vscode/settings.json`, so every setting that picks
 * or starts the CLI must be machine scoped, and the extension must declare what
 * it does in a restricted workspace. These assertions keep those declarations
 * from regressing without a failing test.
 */
import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { test } from 'node:test';

const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'package.json'), 'utf8'));

const properties = manifest?.contributes?.configuration?.properties ?? {};

test('the settings that choose and start the CLI cannot be set by a repository', () => {
  assert.equal(properties['aletheore.executablePath']?.scope, 'machine');
  assert.equal(properties['aletheore.scanOnOpen']?.scope, 'machine');
});

test('the extension declares what it does in an untrusted workspace', () => {
  const untrusted = manifest?.capabilities?.untrustedWorkspaces ?? {};
  assert.equal(untrusted.supported, 'limited');
  assert.deepEqual(untrusted.restrictedConfigurations, [
    'aletheore.executablePath',
    'aletheore.scanOnOpen',
  ]);
});

test('contributes.commands includes showUsages', () => {
  const commands: Array<{ command?: string; title?: string }> = manifest?.contributes?.commands ?? [];
  const showUsages = commands.find((item) => item.command === 'aletheore.showUsages');
  assert.deepEqual(showUsages, {
    command: 'aletheore.showUsages',
    title: 'Aletheore: Show Usages of Symbol Under Cursor',
  });
});

test('contributes.commands includes explainSymbol', () => {
  const commands: Array<{ command?: string; title?: string }> = manifest?.contributes?.commands ?? [];
  const explainSymbol = commands.find((item) => item.command === 'aletheore.explainSymbol');
  assert.deepEqual(explainSymbol, {
    command: 'aletheore.explainSymbol',
    title: 'Aletheore: Explain Symbol Under Cursor',
  });
});

test('contributes.commands includes showBlastRadius', () => {
  const commands: Array<{ command?: string; title?: string }> = manifest?.contributes?.commands ?? [];
  const showBlastRadius = commands.find((item) => item.command === 'aletheore.showBlastRadius');
  assert.deepEqual(showBlastRadius, {
    command: 'aletheore.showBlastRadius',
    title: 'Aletheore: Show Blast Radius',
  });
});

test('contributes.commands includes showFacts', () => {
  const commands: Array<{ command?: string; title?: string }> = manifest?.contributes?.commands ?? [];
  const showFacts = commands.find((item) => item.command === 'aletheore.showFacts');
  assert.deepEqual(showFacts, {
    command: 'aletheore.showFacts',
    title: 'Aletheore: Show Function Facts for This File',
  });
});

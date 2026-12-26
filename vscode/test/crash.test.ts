import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';
import { allowed, buildEvent, Consent, parseFrames, readCliPreference, reportCrash } from '../src/crash';

const versions = { extension: '0.0.1', vscode: '1.90.0' };
const yes: Consent = { telemetryEnabled: true, setting: true, env: undefined, cliPreference: undefined };

test('any one switch turns reports off', () => {
  assert.equal(allowed(yes), true);
  assert.equal(allowed({ ...yes, telemetryEnabled: false }), false);
  assert.equal(allowed({ ...yes, setting: false }), false);
  assert.equal(allowed({ ...yes, env: 'OFF' }), false);
  assert.equal(allowed({ ...yes, cliPreference: false }), false);
});

test('a report holds no path, user name or free text', () => {
  const error = new Error("cannot parse /Users/jane/secret-project/app.py: 'password'");
  error.stack = `Error: ${error.message}
    at explain (/Users/jane/.vscode/extensions/aletheore-0.0.1/out/extension.js:10:5)
    at C:\\Users\\Jane Doe\\ext\\out\\extension.js:20:7`;
  const text = JSON.stringify(buildEvent(error, versions));
  for (const leak of ['jane', 'Jane', 'secret-project', 'password', 'app.py', os.hostname()]) {
    assert.ok(!text.includes(leak), leak);
  }
  assert.deepEqual(parseFrames(error.stack), [
    { function: '?', filename: 'extension.js', lineno: 20, colno: 7 },
    { function: 'explain', filename: 'extension.js', lineno: 10, colno: 5 },
  ]);
});

test('a message worded by the engine is kept', () => {
  const event = buildEvent(new TypeError('x is not a function'), versions) as {
    exception: { values: { value: string }[] };
  };
  assert.equal(event.exception.values[0].value, 'x is not a function');
});

test('sends once per error, never without consent or for system errors, and never throws', async () => {
  const bodies: string[] = [];
  const send = async (_url: string, init: RequestInit) => void bodies.push(String(init.body));
  const error = new RangeError('boom');
  assert.equal(await reportCrash(error, versions, { ...yes, setting: false }, send), false);
  assert.equal(await reportCrash(Object.assign(new Error('x'), { code: 'ENOENT' }), versions, yes, send), false);
  assert.equal(await reportCrash('text', versions, yes, send), false);
  assert.equal(bodies.length, 0);
  assert.equal(await reportCrash(error, versions, yes, send), true);
  assert.equal(await reportCrash(error, versions, yes, send), false);
  assert.equal(bodies.length, 1);
  assert.equal(bodies[0].split('\n').length, 3);
  const offline = async () => { throw new Error('offline'); };
  assert.equal(await reportCrash(new TypeError('other'), versions, yes, offline), false);
});

test("reads the CLI's saved preference", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'aletheore-pref-'));
  assert.equal(readCliPreference(home), undefined);
  fs.mkdirSync(path.join(home, '.config', 'aletheore'), { recursive: true });
  fs.writeFileSync(path.join(home, '.config', 'aletheore', 'preferences.json'), '{"crash_reporting": false}');
  assert.equal(readCliPreference(home), false);
  fs.rmSync(home, { recursive: true });
});

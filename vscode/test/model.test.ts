/**
 * Unit tests for the pure mapping layer. No `vscode` import: these run with
 * `node --test` on the compiled output, in CI without a display.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as model from '../src/model';

test('toRepoPath returns a forward-slash repository path', () => {
  assert.equal(model.toRepoPath('/repo/src/app.py', '/repo'), 'src/app.py');
  assert.equal(model.toRepoPath('/repo/pkg/__init__.py', '/repo/'), 'pkg/__init__.py');
});

test('dependents list is formatted, and an empty one says so', () => {
  assert.deepEqual(model.formatDependents(['src/a.py', './src/b.py']), ['src/a.py', 'src/b.py']);
  assert.deepEqual(model.formatDependents([]), ['No module in the scan imports this file.']);
  assert.deepEqual(model.formatDependents(undefined), ['No module in the scan imports this file.']);
});

test('blast radius formats direct, transitive, test counts, and layer violations', () => {
  const lines = model.formatBlastRadius({
    target: './src/core.py',
    affected_total: 3,
    affected_test_files: 1,
    direct_total: 1,
    transitive_total: 2,
    direct_dependents: ['src/service.py'],
    direct_dependents_truncated: false,
    transitive_dependents: ['./src/api.py', 'tests/test_api.py'],
    transitive_dependents_truncated: false,
    layer_violations: [
      {
        from: 'src/core.py',
        to: 'src/api.py',
        reason: "inner layer 'core' imports outer layer 'api'",
      },
    ],
  });
  assert.deepEqual(lines, [
    'Blast radius for src/core.py',
    'Affected: 3 module(s) (1 test file(s)) — 1 direct, 2 transitive',
    'Direct dependents:',
    '  src/service.py',
    'Transitive dependents:',
    '  src/api.py',
    '  tests/test_api.py',
    'Existing layer violations (1):',
    "  src/core.py -> src/api.py — inner layer 'core' imports outer layer 'api'",
  ]);
});

test('blast radius shows truncation caps and handles empty or missing payloads', () => {
  assert.deepEqual(model.formatBlastRadius(undefined), ['No blast radius data returned.']);
  assert.deepEqual(
    model.formatBlastRadius({
      target: 'src/leaf.py',
      affected_total: 0,
      affected_test_files: 0,
      direct_total: 0,
      transitive_total: 0,
      direct_dependents: [],
      transitive_dependents: [],
      layer_violations: [],
    }),
    ['Blast radius for src/leaf.py', 'No module in the scan depends on this file.'],
  );

  const truncated = model.formatBlastRadius({
    target: 'src/hub.py',
    affected_total: 50,
    affected_test_files: 0,
    direct_total: 10,
    transitive_total: 40,
    direct_dependents: ['src/a.py'],
    direct_dependents_truncated: true,
    transitive_dependents: ['src/b.py'],
    transitive_dependents_truncated: true,
  });
  assert.deepEqual(truncated, [
    'Blast radius for src/hub.py',
    'Affected: 50 module(s) — 10 direct, 40 transitive',
    'Direct dependents (showing 1 of 10):',
    '  src/a.py',
    'Transitive dependents (showing 1 of 40):',
    '  src/b.py',
  ]);
});

test('call edges name the symbol and its site in both directions', () => {
  const payload = {
    target: 'src/t.py:tests_for_data',
    callers: [{ from: 'src/t.py:156', caller: 'tests_for_report', to: 'src/t.py:125', callee: 'tests_for_data', confidence: 'resolved' }],
    callees: [{ from: 'src/t.py:132', caller: 'tests_for_data', to: 'src/scope_filter.py:66', callee: 'resolve_target', confidence: 'resolved' }],
  };
  assert.deepEqual(model.formatCalls(payload, 'callers'), [
    'callers of src/t.py:tests_for_data',
    'tests_for_report — src/t.py:156 [resolved]',
  ]);
  assert.deepEqual(model.formatCalls(payload, 'callees'), [
    'callees of src/t.py:tests_for_data',
    'resolve_target — src/scope_filter.py:66 [resolved]',
  ]);
  assert.deepEqual(model.formatCalls({ callers: [] }, 'callers'), ['callers: none resolved.']);
  assert.deepEqual(
    model.formatCalls(
      { target: 'x.py:f', callers: [{ caller: 'a', from: 'a.py:1' }], total_callers: 71 },
      'callers',
    )[0],
    'callers of x.py:f (showing 1 of 71)',
  );
});

test('tests-for payload keeps the confidence split and the coverage caveat', () => {
  const lines = model.formatTestsFor({
    target: 'src/a.py',
    likely: ['src/tests/test_a.py'],
    transitive_only: ['src/tests/test_b.py'],
    all: ['src/tests/test_a.py', 'src/tests/test_b.py'],
    signals: { direct_imports: 2, naming: 1 },
    coverage: { changed_since_scan: ['src/a.py'] },
    not_covered: ['src/tests'],
  });
  assert.deepEqual(lines, [
    'Tests for src/a.py',
    'Likely: src/tests/test_a.py',
    'Transitive only: src/tests/test_b.py',
    'Signals: 2 direct import(s), 1 naming match(es)',
    'Changed since the scan: src/a.py',
    'Not covered by the scan: src/tests',
  ]);
});

test('formatUsages separates resolved calls, references, and unresolved textual matches', () => {
  const lines = model.formatUsages({
    symbol: 'parse_config',
    definitions: [{ path: 'src/config.py', line: 10, kind: 'function' }],
    groups: [
      {
        definition: { path: 'src/config.py', line: 10, kind: 'function' },
        call_graph: 'ok',
        resolved: [
          {
            path: 'src/app.py',
            line: 42,
            text: 'cfg = parse_config(path)',
            caller: 'main',
            confidence: 'resolved',
          },
        ],
        resolved_total: 2,
        resolved_truncated: 1,
        references: [
          {
            path: 'src/registry.py',
            line: 8,
            text: 'LOADERS = [parse_config]',
            holder: 'LOADERS',
            kind: 'value_ref',
            confidence: 'resolved',
          },
        ],
        references_total: 1,
        references_truncated: 0,
      },
    ],
    remainder: {
      hits: [{ path: 'src/notes.py', line: 3, text: '# calls parse_config' }],
      total: 1,
      truncated: 0,
    },
    coverage: {
      changed_since_scan: ['src/app.py'],
      call_graph: { used: true },
    },
  });
  assert.deepEqual(lines, [
    'Usages of parse_config',
    'Defined (1):',
    '  src/config.py:10 (function)',
    'src/config.py:10 (function) — Resolved calls (2):',
    '  src/app.py:42: cfg = parse_config(path) in main [resolved]',
    '  ... 1 more not shown',
    'src/config.py:10 (function) — References (1):',
    '  src/registry.py:8: LOADERS = [parse_config] in LOADERS [value_ref, resolved]',
    'Unresolved / textual matches (1):',
    '  src/notes.py:3: # calls parse_config',
    'Changed since the scan: src/app.py',
  ]);
});

test('formatUsages handles call graph unavailable, zero usages, and missing payload', () => {
  assert.deepEqual(model.formatUsages(undefined), ['No usages data returned.']);

  assert.deepEqual(
    model.formatUsages({
      symbol: 'helper',
      definitions: [{ path: 'src/a.py', line: 1, kind: 'function' }],
      groups: [
        {
          definition: { path: 'src/a.py', line: 1, kind: 'function' },
          call_graph: 'skipped',
          reason: 'no call graph in this scan',
        },
      ],
      usages: [{ path: 'src/b.py', line: 5, text: 'helper()' }],
      total: 1,
      truncated: 0,
      coverage: { call_graph: { used: false } },
    }),
    [
      'Usages of helper',
      'Defined (1):',
      '  src/a.py:1 (function)',
      'Call graph unavailable (no call graph in this scan); showing textual matches.',
      'Unresolved / textual matches (1):',
      '  src/b.py:5: helper()',
    ],
  );

  assert.deepEqual(
    model.formatUsages({
      symbol: 'unused_fn',
      definitions: [{ path: 'src/a.py', line: 1, kind: 'function' }],
      groups: [
        {
          definition: { path: 'src/a.py', line: 1, kind: 'function' },
          call_graph: 'ok',
          resolved: [],
          resolved_total: 0,
          references: [],
          references_total: 0,
        },
      ],
      remainder: { hits: [], total: 0, truncated: 0 },
      coverage: { call_graph: { used: true } },
    }),
    [
      'Usages of unused_fn',
      'Defined (1):',
      '  src/a.py:1 (function)',
      'No usages found outside its definition.',
    ],
  );

  assert.deepEqual(
    model.formatUsages({
      symbol: 'unused_text_fn',
      usages: [],
      total: 0,
      coverage: { call_graph: { used: false } },
    }),
    [
      'Usages of unused_text_fn',
      'No usages found outside its definition.',
    ],
  );
});

test('formatUsages suppresses no-usages claim when a call-graph group is skipped', () => {
  const lines = model.formatUsages({
    symbol: 'mystery_fn',
    definitions: [{ path: 'src/a.py', line: 10, kind: 'function' }],
    groups: [
      {
        definition: { path: 'src/a.py', line: 10, kind: 'function' },
        call_graph: 'skipped',
        reason: 'unsupported language',
      },
    ],
    remainder: { hits: [], total: 0, truncated: 0 },
    coverage: { call_graph: { used: true } },
  });
  assert.ok(lines.some((line) => line.includes('call graph unavailable (unsupported language)')));
  assert.ok(lines.some((line) => line.includes('inconclusive')));
  assert.ok(!lines.some((line) => line.includes('No usages found')));
});

test('a save refreshes findings only when allowed, trusted and scanned', () => {
  const allowed = { findingsOnSave: true, trusted: true, hasScan: true, scanInFlight: false };
  assert.equal(model.shouldRefreshOnSave(allowed), true);
  // Without a scan a save must not spawn the server, and a scan of its own.
  assert.equal(model.shouldRefreshOnSave({ ...allowed, hasScan: false }), false);
  assert.equal(model.shouldRefreshOnSave({ ...allowed, trusted: false }), false);
  assert.equal(model.shouldRefreshOnSave({ ...allowed, findingsOnSave: false }), false);
});

test('the no-scan notice is said once, and only when a save wanted findings', () => {
  const unscanned = { findingsOnSave: true, trusted: true, hasScan: false, scanInFlight: false };
  assert.equal(model.shouldShowNoScanOnSave(unscanned, false), true);
  assert.equal(model.shouldShowNoScanOnSave(unscanned, true), false); // already said this session
  assert.equal(model.shouldShowNoScanOnSave({ ...unscanned, hasScan: true }, false), false);
  assert.equal(model.shouldShowNoScanOnSave({ ...unscanned, trusted: false }, false), false);
  assert.equal(model.shouldShowNoScanOnSave({ ...unscanned, findingsOnSave: false }, false), false);
});

test('findings are matched by path, tolerating ./ and backslashes', () => {
  const findings = [
    { path: 'src/a.py', line: 3 },
    { path: './src/a.py', line: 4 },
    { path: 'src\\a.py', line: 5 },
    { path: 'src/b.py', line: 6 },
    { path: undefined, line: 7 },
  ];
  assert.deepEqual(
    model.findingsForFile(findings, 'src/a.py').map((f) => f.line),
    [3, 4, 5],
  );
  assert.deepEqual(model.findingsForFile(findings, 'src/c.py'), []);
});

test('absolute finding paths under the repository root are matched', () => {
  const findings = [
    { path: '/work/repo/src/a.py', line: 3 },
    { path: '/elsewhere/src/a.py', line: 4 },
    { path: 'src/a.py', line: 5 },
  ];
  assert.deepEqual(
    model.findingsForFile(findings, 'src/a.py', '/work/repo').map((f) => f.line),
    [3, 5],
  );
  assert.deepEqual(
    model.findingsForFile(findings, 'src/a.py', '/work/repo/').map((f) => f.line),
    [3, 5],
  );
});

test('on Windows, an absolute finding path matches the file whatever its case', () => {
  const platform = Object.getOwnPropertyDescriptor(process, 'platform');
  Object.defineProperty(process, 'platform', { value: 'win32' });
  try {
    const findings = [
      { path: 'C:\\Work\\Repo\\SRC\\A.PY', line: 3 },
      { path: 'src\\b.py', line: 4 },
    ];
    assert.deepEqual(
      model.findingsForFile(findings, 'src/a.py', 'c:\\work\\repo').map((f) => f.line),
      [3],
    );
    // Elsewhere case matters. Pinned, because the host running the tests may be Windows.
    Object.defineProperty(process, 'platform', { value: 'linux' });
    assert.deepEqual(model.findingsForFile([{ path: 'SRC/A.PY', line: 3 }], 'src/a.py'), []);
  } finally {
    Object.defineProperty(process, 'platform', platform as PropertyDescriptor);
  }
});

test('line numbers that are missing, non-numeric or out of range fall back to the first line', () => {
  assert.equal(model.toZeroBasedLine(10), 9);
  assert.equal(model.toZeroBasedLine('7'), 6);
  assert.equal(model.toZeroBasedLine(undefined), 0);
  assert.equal(model.toZeroBasedLine('x'), 0);
  assert.equal(model.toZeroBasedLine(Number.NaN), 0);
  assert.equal(model.toZeroBasedLine(0), 0);
  assert.equal(model.toZeroBasedLine(-3), 0);
});

test('diagnostics are zero-based, severity-mapped, and include secrets', () => {
  const entries = model.diagnosticsFor(
    {
      checked: true,
      findings: [
        { path: 'src/a.py', line: 10, severity: 'high', message: 'command injection', tool: 'semgrep' },
        { path: 'src/a.py', line: 20, severity: 'low', message: 'style', tool: 'pmd' },
        { path: 'src/b.py', line: 1, severity: 'critical', message: 'elsewhere' },
      ],
    },
    [{ path: 'src/a.py', line: 30, secret_type: 'high-entropy string' }],
    'src/a.py',
  );
  assert.deepEqual(entries, [
    { line: 9, column: 0, severity: 'error', message: 'command injection', source: 'aletheore (semgrep)' },
    { line: 19, column: 0, severity: 'info', message: 'style', source: 'aletheore (pmd)' },
    { line: 29, column: 0, severity: 'error', message: 'Possible secret: high-entropy string', source: 'aletheore (secrets)' },
  ]);
});

test('a scan whose scanners were skipped says so instead of implying safety', () => {
  assert.match(
    model.skippedToolsNote({ checked: true, tools_skipped: [{ tool: 'semgrep' }, { tool: 'bandit' }] }) || '',
    /semgrep, bandit did not run/,
  );
  assert.equal(model.skippedToolsNote({ checked: true, tools_skipped: [] }), undefined);
  assert.equal(model.skippedToolsNote({ checked: false, tools_skipped: [{ tool: 'semgrep' }] }), undefined);
});

test('the missing-CLI message names the command, the install command and the link', () => {
  const message = model.missingCliMessage('/repo/.venv/bin/aletheore');
  assert.match(message, /\/repo\/\.venv\/bin\/aletheore/);
  assert.match(message, /pip install aletheore/);
  assert.match(message, /https:\/\/pypi\.org\/project\/aletheore\//);
  assert.match(message, /aletheore\.executablePath/);
});

test('a save while a scan runs does not claim the scan is missing', () => {
  const base = { findingsOnSave: true, trusted: true, hasScan: false };
  assert.equal(model.shouldShowNoScanOnSave({ ...base, scanInFlight: true }, false), false);
  assert.equal(model.shouldShowNoScanOnSave({ ...base, scanInFlight: false }, false), true);
  assert.equal(model.shouldShowNoScanOnSave({ ...base, scanInFlight: false }, true), false);
});

test('ScanTracker joins a running scan instead of starting a second one', async () => {
  const tracker = new model.ScanTracker();
  let started = 0;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const start = async () => {
    started += 1;
    await gate;
  };
  const first = tracker.run('/repo/a', start);
  const second = tracker.run('/repo/a', start);
  assert.equal(first, second);
  assert.equal(tracker.has('/repo/a'), true);
  assert.equal(started, 1);
  release();
  await first;
  assert.equal(tracker.has('/repo/a'), false);

  const other = tracker.run('/repo/b', async () => {});
  assert.equal(tracker.has('/repo/b'), true);
  await other;
  assert.equal(tracker.has('/repo/b'), false);
});

test('a failed scan releases the repository instead of keeping it busy', async () => {
  const tracker = new model.ScanTracker();
  await assert.rejects(() =>
    tracker.run('/repo/c', async () => {
      throw new Error('scan failed');
    }),
  );
  assert.equal(tracker.has('/repo/c'), false);
});

test('findings are stale only when the file was written since the scan started', () => {
  const start = 100_000;
  const end = 130_000;
  // Written during the scan: before air.json, after the start.
  assert.equal(model.isStaleSinceScan(115_000, start, end), true);
  assert.equal(model.isStaleSinceScan(start + 1, start, end), true);
  // Well before the scan began, and after it ended.
  assert.equal(model.isStaleSinceScan(start - 10_000, start, end), false);
  assert.equal(model.isStaleSinceScan(end + 1, start, end), true);
  // Unknown times are never stale.
  assert.equal(model.isStaleSinceScan(Number.NaN, start, end), false);
  assert.equal(model.isStaleSinceScan(115_000, undefined, Number.NaN), false);
});

test('without a recorded start the air.json time is the reference', () => {
  const air = 100_000;
  assert.equal(model.isStaleSinceScan(air + 1, undefined, air), true);
  assert.equal(model.isStaleSinceScan(air - 10_000, undefined, air), false);
});

test('a coarse-timestamp save in the scan second is stale, and so is one just before it', () => {
  const start = 100_000;
  const end = 130_000;
  assert.equal(model.isStaleSinceScan(start, start, end), true);
  assert.equal(model.isStaleSinceScan(start - model.STALE_TOLERANCE_MS + 1, start, end), true);
  assert.equal(model.isStaleSinceScan(start - model.STALE_TOLERANCE_MS, start, end), false);
});

test('the freshness note gives the scan time and flags a file saved during the scan', () => {
  const end = Date.UTC(2026, 11, 11, 10, 0, 0);
  const start = end - 30_000;
  const fresh = model.scanFreshnessNote('src/a.py', start - 60_000, start, end);
  assert.match(fresh, /last scan \(2026-12-11T10:00:00\.000Z\)/);
  assert.doesNotMatch(fresh, /changed since/);
  const stale = model.scanFreshnessNote('src/a.py', start + 10_000, start, end);
  assert.match(stale, /src\/a\.py changed since the last scan \(2026-12-11T10:00:00\.000Z\)/);
});

test('formatExplain formats symbol, callers, callees, tests, signals, facts, refs, and warnings', () => {
  const lines = model.formatExplain({
    symbol: {
      id: 'src/app.py::MyClass.run',
      kind: 'method',
      path: './src/app.py',
      start_line: 12,
      end_line: 24,
      public: true,
    },
    callers: {
      total: 2,
      by_confidence: { resolved: 2 },
      rows: [{ id: 'src/cli.py::main', path: 'src/cli.py', name: 'main', confidence: 'resolved', line: 9 }],
      left_out: 1,
    },
    callees: {
      total: 1,
      by_confidence: { inferred: 1 },
      rows: [{ id: null, path: 'src/ext.py', name: 'helper', confidence: 'inferred', line: 18 }],
      left_out: 0,
    },
    tests: ['src/tests/test_app.py'],
    signals: { churn_count: 4, owners: [{ email: 'dev@example.com', commit_count: 3 }] },
    facts: { total: 2, rows: [{ kind: 'calls.call', line: 18, name: 'helper' }], left_out: 1 },
    referenced_by: {
      total: 1,
      by_kind: { value_ref: 1 },
      rows: [{ id: 'src/reg.py::HANDLERS', path: 'src/reg.py', name: 'HANDLERS', confidence: 'resolved', line: 5, kind: 'value_ref' }],
      left_out: 0,
    },
    references: { total: 0, by_kind: {}, rows: [], left_out: 0 },
    note: 'partial language note',
    stale: true,
    stale_reason: 'files changed in the working tree since the scan',
  });
  assert.deepEqual(lines, [
    'src/app.py::MyClass.run (method, src/app.py:12-24, public)',
    'Callers (2: 2 resolved):',
    '  src/cli.py::main [resolved] line 9',
    '  ... 1 more',
    'Callees (1: 1 inferred):',
    '  src/ext.py::helper (unresolved) [inferred] line 18',
    'Tests reaching it (1): src/tests/test_app.py',
    'File churn: 4 change(s); owners: dev@example.com',
    'Recorded inside it (2):',
    '  call line 18 helper',
    '  ... 1 more',
    'Referenced by, without a call (1: 1 value_ref):',
    '  src/reg.py::HANDLERS [resolved] line 5 (value_ref)',
    'Note: partial language note',
    'Warning: code graph index may be stale (files changed in the working tree since the scan). Run "Aletheore: Scan This Repository" to update it.',
  ]);
});

test('formatExplain handles empty relations, multiple definitions, and missing payload', () => {
  assert.deepEqual(model.formatExplain(undefined), ['No explanation returned.']);

  assert.deepEqual(
    model.formatExplain({
      symbol: { id: 'src/a.py::fn', kind: 'function', path: 'src/a.py', start_line: 1, end_line: 3, public: false },
      callers: { total: 0, by_confidence: {}, rows: [], left_out: 0 },
      callees: { total: 0, by_confidence: {}, rows: [], left_out: 0 },
      tests: [],
      signals: null,
      facts: { total: 0, rows: [], left_out: 0 },
      note: null,
    }),
    [
      'src/a.py::fn (function, src/a.py:1-3, not public)',
      'Callers (0):',
      '  none',
      'Callees (0):',
      '  none',
      'Tests reaching it: none found within two calls.',
    ],
  );

  assert.deepEqual(
    model.formatExplain({
      definitions: [
        { id: 'src/a.py::run', kind: 'function', line: 1 },
        { id: 'src/b.py::run', kind: 'function', line: 10 },
      ],
      note: 'several definitions; call again with one id',
      freshness: { stale: true, reason: 'index is older' },
    }),
    [
      'Multiple definitions found (2):',
      '  src/a.py::run (function, line 1)',
      '  src/b.py::run (function, line 10)',
      'several definitions; call again with one id',
      'Warning: code graph index may be stale (index is older). Run "Aletheore: Scan This Repository" to update it.',
    ],
  );
});

test('formatFacts formats function facts and handles empty or missing payloads', () => {
  assert.deepEqual(model.formatFacts(undefined), ['No function facts extracted for this file.']);
  assert.deepEqual(model.formatFacts([]), ['No function facts extracted for this file.']);

  const lines = model.formatFacts([
    {
      file: 'src/app.py',
      qualified_name: 'Service.save',
      start_line: 10,
      end_line: 25,
      signature: 'def save(self, item: Item) -> bool',
      decorators: ['@transactional'],
      docstring: 'Persist item.\nMore details.',
      guards: [{ line: 12, condition: 'item is None', action: 'raise ValueError', action_line: 13 }],
      calls: [
        {
          line: 15,
          callee_text: 'repo.write',
          args_text: 'item',
          resolved_file: 'src/repo.py',
          resolved_name: 'write',
          confidence: 'resolved',
          when: 'if item.valid',
        },
        { line: 18, callee_text: 'audit', args_text: '', confidence: 'external' },
      ],
      returns: [{ line: 24, text: 'True', status: '200' }],
      raises: [{ line: 13, exc_type: 'ValueError', message: 'missing', status: '400' }],
      fields: [{ line: 16, target: 'self.count', mode: 'write' }],
      flags: ['partial_parse'],
      omitted: [['calls', 3]],
    },
    {
      file: 'src/app.py',
      qualified_name: 'helper',
      start_line: 30,
      end_line: 32,
      signature: 'def helper() -> None',
    },
  ]);

  assert.deepEqual(lines, [
    'Service.save (src/app.py:10-25)',
    '  signature: def save(self, item: Item) -> bool',
    '  decorators: @transactional',
    '  doc: Persist item.',
    '  Guards (1):',
    '    L12: if item is None -> raise ValueError',
    '  Calls (2):',
    '    L15: repo.write(item) -> src/repo.py::write (when if item.valid)',
    '    L18: audit() [external]',
    '  Returns (1):',
    '    L24: True [200]',
    '  Raises (1):',
    '    L13: ValueError: missing [400]',
    '  Fields (1):',
    '    L16: self.count (write)',
    '  Flags: partial_parse',
    '  Omitted: 3 calls',
    '',
    'helper (src/app.py:30-32)',
    '  signature: def helper() -> None',
  ]);
});

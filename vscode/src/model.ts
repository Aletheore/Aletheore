/**
 * Pure payload -> display mapping. Nothing here imports `vscode`, so every
 * branch is testable with plain node:test and the extension file stays a thin
 * shell around these functions.
 *
 * Shapes are the ones the server and CLI actually return (captured on
 * aletheore 0.15.0):
 *   aletheore_imported_by   -> string[]
 *   aletheore_get_blast_radius -> { target, affected_total, affected_test_files, direct_total, transitive_total, direct_dependents[], direct_dependents_truncated, transitive_dependents[], transitive_dependents_truncated, layer_violations[] }
 *   aletheore_calls         -> { target?, callers: CallEdge[], callees: CallEdge[], note? }
 *   aletheore_explain       -> { symbol, callers, callees, tests[], signals, facts, note, referenced_by, references, stale?, stale_reason? } | { definitions[], note, freshness }
 *   aletheore_static_analysis -> { checked, tools_run, tools_skipped, findings: Finding[] }
 *   aletheore_secrets       -> SecretFinding[] (per file)
 *   tests-for --json        -> { target, likely[], transitive_only[], all[], signals, coverage, not_covered[] }
 *   usages --json           -> { symbol, name, definitions[], usages[], total, left_out, truncated, search, groups[], remainder, resolved_left_out, coverage }
 *   facts <file> --json     -> FunctionFactItem[]
 */
import * as path from 'node:path';

export interface LayerViolation {
  from?: string;
  to?: string;
  reason?: string;
}

export interface FactCall {
  line?: number;
  callee_text?: string;
  args_text?: string;
  resolved_file?: string | null;
  resolved_name?: string | null;
  confidence?: string;
  col?: number;
  when?: string;
}

export interface FactGuard {
  line?: number;
  condition?: string;
  action?: string;
  action_line?: number;
}

export interface FactReturn {
  line?: number;
  text?: string;
  status?: string | null;
}

export interface FactRaise {
  line?: number;
  exc_type?: string;
  message?: string | null;
  status?: string | null;
}

export interface FactFieldAccess {
  line?: number;
  target?: string;
  mode?: string;
}

export interface FunctionFactItem {
  file?: string;
  qualified_name?: string;
  start_line?: number;
  end_line?: number;
  signature?: string;
  decorators?: string[];
  docstring?: string | null;
  calls?: FactCall[];
  guards?: FactGuard[];
  returns?: FactReturn[];
  raises?: FactRaise[];
  fields?: FactFieldAccess[];
  flags?: string[];
  omitted?: Array<[string, number]>;
}

export interface BlastRadiusPayload {
  target?: string;
  affected_total?: number;
  affected_test_files?: number;
  direct_total?: number;
  transitive_total?: number;
  direct_dependents?: string[];
  direct_dependents_truncated?: boolean;
  direct_dependents_non_test?: string[];
  transitive_dependents?: string[];
  transitive_dependents_truncated?: boolean;
  symbol?: string;
  confirmed_callers?: string[];
  same_file_caller?: boolean;
  layer_violations?: LayerViolation[];
}

export interface CallEdge {
  from?: string;
  caller?: string;
  to?: string;
  callee?: string;
  confidence?: string;
}

export interface CallsPayload {
  target?: string;
  callers?: CallEdge[];
  callees?: CallEdge[];
  total_callers?: number;
  total_callees?: number;
  truncated?: boolean;
  note?: string;
}

export interface ExplainSymbolInfo {
  id: string;
  kind: string;
  path: string;
  start_line: number;
  end_line: number;
  public?: boolean;
}

export interface ExplainEdgeRow {
  id?: string | null;
  path?: string;
  name?: string;
  confidence?: string;
  line?: number;
  kind?: string;
}

export interface ExplainEdgeSummary {
  total?: number;
  by_confidence?: Record<string, number>;
  by_kind?: Record<string, number>;
  rows?: ExplainEdgeRow[];
  left_out?: number;
}

export interface ExplainSignals {
  churn_count?: number;
  owners?: Array<{ email?: string; commit_count?: number }>;
}

export interface ExplainFactRow {
  kind: string;
  line: number;
  name?: string;
}

export interface ExplainFacts {
  total?: number;
  by_kind?: Record<string, number>;
  rows?: ExplainFactRow[];
  left_out?: number;
}

export interface ExplainCandidate {
  id: string;
  kind: string;
  line: number;
}

export interface ExplainFreshness {
  stale?: boolean;
  reason?: string | null;
}

export interface ExplainPayload {
  symbol?: ExplainSymbolInfo;
  callers?: ExplainEdgeSummary;
  callees?: ExplainEdgeSummary;
  tests?: string[];
  signals?: ExplainSignals | null;
  facts?: ExplainFacts;
  note?: string | null;
  referenced_by?: ExplainEdgeSummary;
  references?: ExplainEdgeSummary;
  stale?: boolean;
  stale_reason?: string | null;
  definitions?: ExplainCandidate[];
  freshness?: ExplainFreshness;
}

export interface Finding {
  tool?: string;
  rule_id?: string;
  severity?: string;
  type?: string;
  path?: string;
  line?: number;
  message?: string;
}

export interface SkippedTool {
  tool?: string;
  reason?: string;
}

export interface StaticAnalysisPayload {
  checked?: boolean;
  tools_run?: string[];
  tools_skipped?: SkippedTool[];
  findings?: Finding[];
}

export interface SecretFinding extends Finding {
  secret_type?: string;
  match?: string;
}

export interface TestsForPayload {
  target: string;
  likely?: string[];
  transitive_only?: string[];
  all?: string[];
  signals?: { direct_imports?: number; naming?: number };
  coverage?: { changed_since_scan?: string[] };
  not_covered?: string[];
}

export interface UsageDefinition {
  path: string;
  line: number;
  kind: string;
}

export interface UsageHit {
  path: string;
  line: number;
  text: string;
}

export interface ResolvedUsageCall extends UsageHit {
  caller?: string;
  confidence?: string;
}

export interface ResolvedUsageReference extends UsageHit {
  holder?: string;
  kind?: string;
  confidence?: string;
}

export interface UsageGroup {
  definition: UsageDefinition;
  call_graph?: string;
  reason?: string;
  resolved?: ResolvedUsageCall[];
  resolved_total?: number;
  resolved_left_out?: number;
  resolved_truncated?: number;
  references?: ResolvedUsageReference[] | null;
  references_total?: number;
  references_by_kind?: Record<string, number>;
  references_truncated?: number;
}

export interface UsageRemainder {
  hits?: UsageHit[];
  total?: number;
  left_out?: number;
  truncated?: number;
  attributed_to?: { path: string; line: number } | null;
}

export interface UsagesPayload {
  symbol: string;
  name?: string;
  definitions?: UsageDefinition[];
  usages?: UsageHit[];
  total?: number;
  left_out?: number;
  truncated?: number;
  search?: string;
  groups?: UsageGroup[];
  remainder?: UsageRemainder;
  resolved_left_out?: number;
  coverage?: {
    changed_since_scan?: string[] | null;
    call_graph?: {
      used?: boolean;
      truncated?: boolean;
      source?: string;
      failed_languages?: string[];
      by_language?: Record<string, { edges?: number; call_sites?: number; unresolved?: number }>;
    };
  };
}

export interface DiagnosticEntry {
  line: number;
  column: number;
  severity: 'error' | 'warning' | 'info';
  message: string;
  source: string;
}

/** Repository-relative path for an absolute file, with forward slashes. */
export function toRepoPath(filePath: string, repoPath: string): string {
  return path.relative(repoPath, filePath).split(path.sep).join('/');
}

/** A label that stays readable in a quick pick without the repository prefix. */
export function shortLabel(file: string): string {
  return file.replace(/^\.\//, '');
}

export function formatDependents(dependents: string[] | undefined): string[] {
  const rows = (dependents || []).filter((item) => typeof item === 'string' && item.length > 0);
  if (rows.length === 0) {
    return ['No module in the scan imports this file.'];
  }
  return rows.map(shortLabel);
}

export function formatBlastRadius(payload: BlastRadiusPayload | undefined): string[] {
  if (!payload) {
    return ['No blast radius data returned.'];
  }
  const target = payload.target ? shortLabel(payload.target) : 'this file';
  const direct = (payload.direct_dependents || [])
    .filter((item) => typeof item === 'string' && item.length > 0)
    .map(shortLabel);
  const transitive = (payload.transitive_dependents || [])
    .filter((item) => typeof item === 'string' && item.length > 0)
    .map(shortLabel);
  const directTotal = typeof payload.direct_total === 'number' ? payload.direct_total : direct.length;
  const transitiveTotal = typeof payload.transitive_total === 'number' ? payload.transitive_total : transitive.length;
  const affectedTotal =
    typeof payload.affected_total === 'number' ? payload.affected_total : directTotal + transitiveTotal;
  const violations = payload.layer_violations || [];

  const lines: string[] = [`Blast radius for ${target}`];
  if (affectedTotal === 0 && direct.length === 0 && transitive.length === 0) {
    lines.push('No module in the scan depends on this file.');
  } else {
    const testCount =
      typeof payload.affected_test_files === 'number' && payload.affected_test_files > 0
        ? ` (${payload.affected_test_files} test file(s))`
        : '';
    lines.push(`Affected: ${affectedTotal} module(s)${testCount} — ${directTotal} direct, ${transitiveTotal} transitive`);
  }

  if (direct.length > 0) {
    const cap =
      payload.direct_dependents_truncated || directTotal > direct.length
        ? ` (showing ${direct.length} of ${directTotal})`
        : '';
    lines.push(`Direct dependents${cap}:`);
    for (const file of direct) {
      lines.push(`  ${file}`);
    }
  }

  if (transitive.length > 0) {
    const cap =
      payload.transitive_dependents_truncated || transitiveTotal > transitive.length
        ? ` (showing ${transitive.length} of ${transitiveTotal})`
        : '';
    lines.push(`Transitive dependents${cap}:`);
    for (const file of transitive) {
      lines.push(`  ${file}`);
    }
  }

  if (violations.length > 0) {
    lines.push(`Existing layer violations (${violations.length}):`);
    for (const violation of violations) {
      const from = violation.from ? shortLabel(violation.from) : '(unknown)';
      const to = violation.to ? shortLabel(violation.to) : '(unknown)';
      const reason = violation.reason ? ` — ${violation.reason}` : '';
      lines.push(`  ${from} -> ${to}${reason}`);
    }
  }

  return lines;
}

function edgeLine(edge: CallEdge, direction: 'caller' | 'callee'): string {
  const name = direction === 'caller' ? edge.caller : edge.callee;
  const site = direction === 'caller' ? edge.from : edge.to;
  const confidence = edge.confidence ? ` [${edge.confidence}]` : '';
  return `${name || '(anonymous)'} — ${site || '(unknown site)'}${confidence}`;
}

export function formatCalls(payload: CallsPayload | undefined, direction: 'callers' | 'callees'): string[] {
  const edges = (direction === 'callers' ? payload?.callers : payload?.callees) || [];
  const header = payload?.target ? `${direction} of ${payload.target}` : direction;
  if (edges.length === 0) {
    return [`${header}: none resolved.`];
  }
  // The server caps an edge list but has reported `truncated: false` alongside
  // a larger total, so the displayed count is what decides whether to warn.
  const total = direction === 'callers' ? payload?.total_callers : payload?.total_callees;
  const cap = typeof total === 'number' && total > edges.length ? ` (showing ${edges.length} of ${total})` : '';
  return [`${header}${cap}`, ...edges.map((edge) => edgeLine(edge, direction === 'callers' ? 'caller' : 'callee'))];
}

function formatExplainBreakdown(counts: Record<string, number> | undefined): string {
  if (!counts) {
    return '';
  }
  return Object.entries(counts)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => `${value} ${key}`)
    .join(', ');
}

function formatExplainEdgeRow(row: ExplainEdgeRow, includeKind: boolean): string {
  const target = row.id || `${shortLabel(row.path || '(unknown)')}::${row.name || '(anonymous)'} (unresolved)`;
  const conf = row.confidence ? ` [${row.confidence}]` : '';
  const line = typeof row.line === 'number' ? ` line ${row.line}` : '';
  const kind = includeKind && row.kind ? ` (${row.kind})` : '';
  return `  ${target}${conf}${line}${kind}`;
}

function appendExplainEdgeSection(
  lines: string[],
  label: string,
  summary: ExplainEdgeSummary | undefined,
  options: { includeKind: boolean; showEmpty: boolean },
): void {
  const rows = summary?.rows || [];
  const total = summary?.total ?? rows.length;
  if (!options.showEmpty && total === 0 && rows.length === 0) {
    return;
  }
  const counts = options.includeKind ? summary?.by_kind : summary?.by_confidence;
  const breakdown = formatExplainBreakdown(counts);
  lines.push(`${label} (${total}${breakdown ? `: ${breakdown}` : ''}):`);
  if (rows.length === 0) {
    lines.push('  none');
  } else {
    for (const row of rows) {
      lines.push(formatExplainEdgeRow(row, options.includeKind));
    }
    if ((summary?.left_out ?? 0) > 0) {
      lines.push(`  ... ${summary?.left_out} more`);
    }
  }
}

function staleIndexWarning(reason?: string | null): string {
  const detail = reason ? ` (${reason})` : '';
  return `Warning: code graph index may be stale${detail}. Run "Aletheore: Scan This Repository" to update it.`;
}

export function formatExplain(payload: ExplainPayload | undefined): string[] {
  if (!payload) {
    return ['No explanation returned.'];
  }
  if (!payload.symbol && payload.definitions) {
    const lines: string[] = [`Multiple definitions found (${payload.definitions.length}):`];
    for (const def of payload.definitions) {
      lines.push(`  ${def.id} (${def.kind}, line ${def.line})`);
    }
    if (payload.note) {
      lines.push(payload.note);
    }
    if (payload.freshness?.stale) {
      lines.push(staleIndexWarning(payload.freshness.reason));
    }
    return lines;
  }

  const lines: string[] = [];
  if (payload.symbol) {
    const sy = payload.symbol;
    const visibility = sy.public === undefined ? '' : `, ${sy.public ? 'public' : 'not public'}`;
    lines.push(`${sy.id} (${sy.kind}, ${shortLabel(sy.path)}:${sy.start_line}-${sy.end_line}${visibility})`);
  }

  appendExplainEdgeSection(lines, 'Callers', payload.callers, { includeKind: false, showEmpty: true });
  appendExplainEdgeSection(lines, 'Callees', payload.callees, { includeKind: false, showEmpty: true });

  const tests = (payload.tests || []).filter((item) => typeof item === 'string' && item.length > 0);
  if (tests.length > 0) {
    lines.push(`Tests reaching it (${tests.length}): ${tests.map(shortLabel).join(', ')}`);
  } else {
    lines.push('Tests reaching it: none found within two calls.');
  }

  if (payload.signals) {
    const churn = payload.signals.churn_count ?? 0;
    const owners = (payload.signals.owners || [])
      .slice(0, 3)
      .map((owner) => owner.email)
      .filter((email): email is string => Boolean(email));
    const ownerSuffix = owners.length > 0 ? `; owners: ${owners.join(', ')}` : '';
    lines.push(`File churn: ${churn} change(s)${ownerSuffix}`);
  }

  const factRows = payload.facts?.rows || [];
  const factTotal = payload.facts?.total ?? factRows.length;
  if (factTotal > 0 || factRows.length > 0) {
    lines.push(`Recorded inside it (${factTotal}):`);
    for (const row of factRows) {
      const shortKind = row.kind.includes('.') ? row.kind.split('.').slice(1).join('.') : row.kind;
      const name = row.name ? ` ${row.name}` : '';
      lines.push(`  ${shortKind} line ${row.line}${name}`);
    }
    if ((payload.facts?.left_out ?? 0) > 0) {
      lines.push(`  ... ${payload.facts?.left_out} more`);
    }
  }

  appendExplainEdgeSection(lines, 'Referenced by, without a call', payload.referenced_by, {
    includeKind: true,
    showEmpty: false,
  });
  appendExplainEdgeSection(lines, 'References, without a call', payload.references, {
    includeKind: true,
    showEmpty: false,
  });

  if (payload.note) {
    lines.push(`Note: ${payload.note}`);
  }
  if (payload.stale) {
    lines.push(staleIndexWarning(payload.stale_reason));
  }
  return lines;
}

export function formatTestsFor(payload: TestsForPayload): string[] {
  const lines: string[] = [`Tests for ${payload.target}`];
  const likely = payload.likely || [];
  const transitive = payload.transitive_only || [];
  lines.push(`Likely: ${likely.length ? likely.join(', ') : 'none'}`);
  if (transitive.length > 0) {
    lines.push(`Transitive only: ${transitive.join(', ')}`);
  }
  const direct = payload.signals?.direct_imports ?? 0;
  const naming = payload.signals?.naming ?? 0;
  lines.push(`Signals: ${direct} direct import(s), ${naming} naming match(es)`);
  const changed = payload.coverage?.changed_since_scan || [];
  if (changed.length > 0) {
    lines.push(`Changed since the scan: ${changed.join(', ')}`);
  }
  if ((payload.not_covered || []).length > 0) {
    lines.push(`Not covered by the scan: ${(payload.not_covered || []).join(', ')}`);
  }
  return lines;
}

function usageHitLine(hit: UsageHit): string {
  return `${shortLabel(hit.path)}:${hit.line}: ${hit.text}`;
}

export function formatUsages(payload: UsagesPayload | undefined): string[] {
  if (!payload) {
    return ['No usages data returned.'];
  }
  const lines: string[] = [`Usages of ${payload.symbol}`];
  const defs = payload.definitions || [];
  if (defs.length > 0) {
    lines.push(`Defined (${defs.length}):`);
    for (const def of defs) {
      lines.push(`  ${shortLabel(def.path)}:${def.line} (${def.kind})`);
    }
  }

  const graphUsed = Boolean(payload.coverage?.call_graph?.used);
  const groups = payload.groups || [];

  if (!graphUsed) {
    const reasons = [...new Set(groups.map((g) => g.reason).filter((r): r is string => Boolean(r)))].sort();
    if (reasons.length > 0) {
      lines.push(`Call graph unavailable (${reasons.join('; ')}); showing textual matches.`);
    }
    const usages = payload.usages || [];
    const total = payload.total ?? usages.length;
    if (usages.length === 0 && total === 0) {
      lines.push('No usages found outside its definition.');
    } else {
      lines.push(`Unresolved / textual matches (${total}):`);
      for (const hit of usages) {
        lines.push(`  ${usageHitLine(hit)}`);
      }
      if ((payload.truncated ?? 0) > 0) {
        lines.push(`  ... ${payload.truncated} more not shown`);
      }
    }
  } else {
    let totalResolved = 0;
    let totalRefs = 0;
    let hasUnavailableGroup = false;
    for (const group of groups) {
      const def = group.definition;
      const head = `${shortLabel(def.path)}:${def.line} (${def.kind})`;
      if (group.call_graph !== 'ok') {
        hasUnavailableGroup = true;
        lines.push(`${head} — call graph unavailable (${group.reason || group.call_graph || 'unknown'})`);
        continue;
      }
      const resolved = group.resolved || [];
      const resolvedCount = group.resolved_total ?? resolved.length;
      totalResolved += resolvedCount;
      if (resolvedCount > 0 || resolved.length > 0) {
        lines.push(`${head} — Resolved calls (${resolvedCount}):`);
        for (const hit of resolved) {
          const caller = hit.caller ? ` in ${hit.caller}` : '';
          const confidence = hit.confidence ? ` [${hit.confidence}]` : '';
          lines.push(`  ${usageHitLine(hit)}${caller}${confidence}`);
        }
        if ((group.resolved_truncated ?? 0) > 0) {
          lines.push(`  ... ${group.resolved_truncated} more not shown`);
        }
      }
      const refs = group.references || [];
      const refsCount = group.references_total ?? refs.length;
      totalRefs += refsCount;
      if (refsCount > 0 || refs.length > 0) {
        lines.push(`${head} — References (${refsCount}):`);
        for (const ref of refs) {
          const holder = ref.holder ? ` in ${ref.holder}` : '';
          const meta = [ref.kind, ref.confidence].filter(Boolean).join(', ');
          const badge = meta ? ` [${meta}]` : '';
          lines.push(`  ${usageHitLine(ref)}${holder}${badge}`);
        }
        if ((group.references_truncated ?? 0) > 0) {
          lines.push(`  ... ${group.references_truncated} more not shown`);
        }
      }
    }

    const remainderHits = payload.remainder?.hits || [];
    const remainderTotal = payload.remainder?.total ?? remainderHits.length;
    if (remainderTotal > 0 || remainderHits.length > 0) {
      lines.push(`Unresolved / textual matches (${remainderTotal}):`);
      for (const hit of remainderHits) {
        lines.push(`  ${usageHitLine(hit)}`);
      }
      if ((payload.remainder?.truncated ?? 0) > 0) {
        lines.push(`  ... ${payload.remainder?.truncated} more not shown`);
      }
    }

    if (totalResolved === 0 && totalRefs === 0 && remainderTotal === 0) {
      if (hasUnavailableGroup) {
        lines.push('Usage results are inconclusive because call graph data was unavailable for one or more definitions.');
      } else {
        lines.push('No usages found outside its definition.');
      }
    }
  }

  const changed = payload.coverage?.changed_since_scan || [];
  if (changed.length > 0) {
    lines.push(`Changed since the scan: ${changed.join(', ')}`);
  }
  return lines;
}

/** Formats `aletheore facts <file> --json` entries for the Output channel. */
export function formatFacts(items: FunctionFactItem[] | undefined): string[] {
  if (!items || items.length === 0) {
    return ['No function facts extracted for this file.'];
  }
  const lines: string[] = [];
  items.forEach((fn, index) => {
    if (index > 0) {
      lines.push('');
    }
    const loc = `${fn.file || '?'}:${fn.start_line ?? '?'}-${fn.end_line ?? '?'}`;
    lines.push(`${fn.qualified_name || '(anonymous)'} (${loc})`);
    if (fn.signature) {
      lines.push(`  signature: ${fn.signature}`);
    }
    if (fn.decorators && fn.decorators.length > 0) {
      lines.push(`  decorators: ${fn.decorators.join(', ')}`);
    }
    if (fn.docstring) {
      const firstDocLine = fn.docstring.trim().split('\n')[0];
      if (firstDocLine) {
        lines.push(`  doc: ${firstDocLine}`);
      }
    }
    if (fn.guards && fn.guards.length > 0) {
      lines.push(`  Guards (${fn.guards.length}):`);
      for (const guard of fn.guards) {
        lines.push(`    L${guard.line ?? '?'}: if ${guard.condition || '?'} -> ${guard.action || '?'}`);
      }
    }
    if (fn.calls && fn.calls.length > 0) {
      lines.push(`  Calls (${fn.calls.length}):`);
      for (const call of fn.calls) {
        const target = call.resolved_name && call.resolved_file
          ? ` -> ${call.resolved_file}::${call.resolved_name}`
          : call.confidence ? ` [${call.confidence}]` : '';
        const branch = call.when ? ` (when ${call.when})` : '';
        lines.push(`    L${call.line ?? '?'}: ${call.callee_text || '?'}(${call.args_text || ''})${target}${branch}`);
      }
    }
    if (fn.returns && fn.returns.length > 0) {
      lines.push(`  Returns (${fn.returns.length}):`);
      for (const ret of fn.returns) {
        const status = ret.status ? ` [${ret.status}]` : '';
        lines.push(`    L${ret.line ?? '?'}: ${ret.text || ''}${status}`);
      }
    }
    if (fn.raises && fn.raises.length > 0) {
      lines.push(`  Raises (${fn.raises.length}):`);
      for (const exc of fn.raises) {
        const msg = exc.message ? `: ${exc.message}` : '';
        const status = exc.status ? ` [${exc.status}]` : '';
        lines.push(`    L${exc.line ?? '?'}: ${exc.exc_type || '?'}${msg}${status}`);
      }
    }
    if (fn.fields && fn.fields.length > 0) {
      lines.push(`  Fields (${fn.fields.length}):`);
      for (const field of fn.fields) {
        lines.push(`    L${field.line ?? '?'}: ${field.target || '?'} (${field.mode || 'read'})`);
      }
    }
    if (fn.flags && fn.flags.length > 0) {
      lines.push(`  Flags: ${fn.flags.join(', ')}`);
    }
    if (fn.omitted && fn.omitted.length > 0) {
      lines.push(`  Omitted: ${fn.omitted.map(([kind, count]) => `${count} ${kind}`).join(', ')}`);
    }
  });
  return lines;
}

/**
 * Findings whose `path` is this file. Most scanners report repository-relative
 * paths, but some pass through what the tool printed, which can be absolute;
 * given the repository root, an absolute path under it is made relative first.
 */
export function findingsForFile<T extends Finding>(
  findings: T[] | undefined,
  repoPathOfFile: string,
  repoRoot?: string,
): T[] {
  const wanted = normalize(repoPathOfFile);
  const root = repoRoot ? normalize(repoRoot).replace(/\/+$/, '') : '';
  return (findings || []).filter((finding) => {
    let candidate = normalize(finding.path || '');
    if (root && sameStart(candidate, `${root}/`)) {
      candidate = candidate.slice(root.length + 1);
    }
    return candidate.length > 0 && samePath(candidate, wanted);
  });
}

function normalize(value: string): string {
  return value.replace(/\\/g, '/').replace(/^\.\//, '').trim();
}

/** Path equality that ignores case on Windows, where paths are case-insensitive. */
function samePath(a: string, b: string): boolean {
  return process.platform === 'win32' ? a.toLowerCase() === b.toLowerCase() : a === b;
}

/** Prefix test that ignores case on Windows, where paths are case-insensitive. */
function sameStart(value: string, prefix: string): boolean {
  return process.platform === 'win32'
    ? value.toLowerCase().startsWith(prefix.toLowerCase())
    : value.startsWith(prefix);
}

/**
 * Aletheore lines are one-based; VS Code's are zero-based. A missing,
 * non-numeric or non-positive line falls back to the first line rather than
 * producing NaN, which a VS Code Range would reject.
 */
export function toZeroBasedLine(line: unknown): number {
  const value = typeof line === 'string' ? Number(line) : line;
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 1) {
    return 0;
  }
  return Math.floor(value) - 1;
}

export function severityOf(severity: string | undefined): DiagnosticEntry['severity'] {
  switch ((severity || '').toLowerCase()) {
    case 'critical':
    case 'high':
    case 'error':
      return 'error';
    case 'low':
    case 'info':
    case 'note':
      return 'info';
    default:
      return 'warning';
  }
}

/**
 * Static-analysis and secret findings for one file, in the shape the Problems
 * panel needs. Line 1 of the file becomes line 0 here: VS Code diagnostics are
 * zero-based, Aletheore's are one-based.
 */
export function diagnosticsFor(
  staticAnalysis: StaticAnalysisPayload | undefined,
  secrets: SecretFinding[] | undefined,
  repoPathOfFile: string,
  repoRoot?: string,
): DiagnosticEntry[] {
  const entries: DiagnosticEntry[] = [];
  for (const finding of findingsForFile(staticAnalysis?.findings, repoPathOfFile, repoRoot)) {
    entries.push({
      line: toZeroBasedLine(finding.line),
      column: 0,
      severity: severityOf(finding.severity),
      message: finding.message || finding.rule_id || 'Aletheore finding',
      source: `aletheore (${finding.tool || 'static analysis'})`,
    });
  }
  for (const finding of findingsForFile(secrets, repoPathOfFile, repoRoot)) {
    entries.push({
      line: toZeroBasedLine(finding.line),
      column: 0,
      severity: 'error',
      message: `Possible secret: ${finding.secret_type || finding.rule_id || finding.message || 'match'}`,
      source: 'aletheore (secrets)',
    });
  }
  return entries;
}

/**
 * Slack, in milliseconds, when comparing a file's modification time with the
 * scan. Some filesystems keep 1-2 s timestamps, so a save in the same second
 * as the scan start reads as equal to it. The tolerance errs on the safe side:
 * a file saved up to this long before the scan began is also called stale.
 */
export const STALE_TOLERANCE_MS = 2000;

/**
 * Findings come from the last `aletheore scan`, not from the text on disk. The
 * scan reads files while it runs, so a file written at any point since the scan
 * STARTED may differ from what it analysed; comparing with the scan's end
 * (when `air.json` is written) would miss a save made during the scan.
 *
 * The reference is `scanStartedMs` when the extension ran the scan, else the
 * `air.json` time (the best bound for a scan the extension did not run). The
 * file is stale when its time is within `STALE_TOLERANCE_MS` of the reference
 * or later. Unknown (non-finite) times are never called stale.
 */
export function isStaleSinceScan(
  fileMtimeMs: number,
  scanStartedMs: number | undefined,
  airJsonMtimeMs: number,
): boolean {
  const reference = scanStartedMs !== undefined && Number.isFinite(scanStartedMs) ? scanStartedMs : airJsonMtimeMs;
  return Number.isFinite(fileMtimeMs) && Number.isFinite(reference) && fileMtimeMs > reference - STALE_TOLERANCE_MS;
}

/** The output-channel line that says which scan the findings are from, and whether the file has changed since. */
export function scanFreshnessNote(
  relPath: string,
  fileMtimeMs: number,
  scanStartedMs: number | undefined,
  airJsonMtimeMs: number,
): string {
  const when = new Date(airJsonMtimeMs).toISOString();
  if (isStaleSinceScan(fileMtimeMs, scanStartedMs, airJsonMtimeMs)) {
    return `Aletheore: ${relPath} changed since the last scan (${when}); findings may be on old lines. Run "Aletheore: Scan This Repository" to update them.`;
  }
  return `Aletheore: findings are from the last scan (${when}).`;
}

/** What the Problems panel should say when a scanner never ran. */
export function skippedToolsNote(payload: StaticAnalysisPayload | undefined): string | undefined {
  const skipped = (payload?.tools_skipped || []).map((item) => item.tool).filter(Boolean);
  if (!payload?.checked || skipped.length === 0) {
    return undefined;
  }
  return `Aletheore: ${skipped.join(', ')} did not run in this scan, so absence of findings is not proof of safety.`;
}

export const NO_SCAN_MESSAGE =
  'No Aletheore scan for this repository yet. Run "Aletheore: Scan This Repository" (a scan of a large repository takes tens of seconds).';

export const NO_INDEX_MESSAGE =
  'No Aletheore code graph index for this repository yet. Run "Aletheore: Scan This Repository" to build it.';

/** Everything the save handler needs before it asks for findings. */
export interface SaveState {
  findingsOnSave: boolean;
  trusted: boolean;
  hasScan: boolean;
  /** A scan for this repository is running right now, so `.aletheore/air.json` is not written yet. */
  scanInFlight: boolean;
}

/**
 * One scan per repository at a time. A second request for the same repository
 * joins the running one instead of starting a rival scan on the same
 * `.aletheore` directory; a request for another repository starts its own.
 */
export class ScanTracker {
  private readonly running = new Map<string, Promise<void>>();

  has(repoPath: string): boolean {
    return this.running.has(repoPath);
  }

  run(repoPath: string, start: () => Promise<void>): Promise<void> {
    const existing = this.running.get(repoPath);
    if (existing) {
      return existing;
    }
    const promise = start();
    this.running.set(repoPath, promise);
    const clear = () => {
      if (this.running.get(repoPath) === promise) {
        this.running.delete(repoPath);
      }
    };
    // Both settlements clear the entry: a failed scan must not make the
    // repository look busy forever.
    promise.then(clear, clear);
    return promise;
  }
}

/**
 * A save is allowed to refresh findings, never to start a scan, and asking a
 * repository that has no scan only spawns a server that answers "no scan yet".
 * So the save path is a no-op unless all three hold; the one thing it may still
 * do is say that notice once (see `shouldShowNoScanOnSave`).
 */
export function shouldRefreshOnSave(state: SaveState): boolean {
  return state.findingsOnSave && state.trusted && state.hasScan;
}

/**
 * The one thing worth saying on a save: a repository with no scan, where the
 * Problems panel will stay empty. Once per repository per session, and only
 * when a refresh was actually wanted — the notice offers the scan command, it
 * never starts one.
 *
 * A scan that is still running is not a missing scan: `air.json` appears only
 * when it finishes, so the notice would be wrong and its "Scan now" button
 * would queue a second scan behind the first.
 */
export function shouldShowNoScanOnSave(state: SaveState, alreadyNotified: boolean): boolean {
  return state.findingsOnSave && state.trusted && !state.hasScan && !state.scanInFlight && !alreadyNotified;
}

/** A cloned repository may ship both settings and a `.venv`, so nothing runs until it is trusted. */
export const UNTRUSTED_WORKSPACE_MESSAGE =
  'This workspace is not trusted, so Aletheore did not run anything from it. Trust the workspace to use its commands.';

export function missingCliMessage(command: string): string {
  return `The aletheore CLI was not found (${command}). Install it with "pip install aletheore" `
    + '(https://pypi.org/project/aletheore/), or set "aletheore.executablePath".';
}

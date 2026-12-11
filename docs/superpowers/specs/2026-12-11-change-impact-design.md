# Change impact: design

Date: 2026-12-11. Status: draft for approval. Nothing is built yet.
Second step of `2026-12-11-engineering-intelligence-design.md` (in PR #1594); runtime-error resolution was the first.

## Intent and why

Before changing code, a developer or a coding agent asks "what does this touch?". Today Aletheore can say which files
import a file (`aletheore_get_blast_radius`), who calls a symbol one hop out (`aletheore_calls`), and which tests are
candidates by import and filename (`tests_for`). Nothing answers it for a *change*: no input that is a diff or a set of
symbols, no transitive caller walk, no list of affected endpoints, and no statement of what the answer cannot see.

`aletheore_change_impact` takes a proposed or in-progress change and returns what it reaches, with evidence for every
line and an explicit account of what the evidence cannot tell.

## Goals

1. **Three inputs, one engine.** A symbol (`FILE:SYMBOL`), a file, or a diff (working tree against `HEAD`, or against a base ref).
2. **Callers, transitively.** Walk the stored call graph from the changed symbols, with depth and size caps, the lowest
   edge confidence along each path, and the call site (file:line) of each hop.
3. **Importers as the fallback layer.** Files that import a changed file but were not reached through a call edge are listed
   separately and labelled "imports it; not shown to call it". They cover dynamic dispatch and languages where call edges are thin.
4. **Endpoints.** Which API endpoints have a changed or affected symbol on a call path to their handler, with observed traffic
   (requests, errors) when OTLP traces were ingested.
5. **Tests.** Tests that reach a changed symbol through the call graph (with depth), the import and filename candidates from
   `tests_for` marked as lower confidence, and a list of affected symbols with no test reaching them.
6. **Signature changes (diff input).** Whether a changed function's parameters changed, and whether the change is
   backward compatible under the existing `signature_diff` rule.
7. **A transparent risk summary.** Level (low, medium, high) with the list of reasons it fired, never a bare score.
8. **Honest coverage.** Every answer carries the call graph's own numbers: edges, unresolved call sites, external calls,
   truncation, languages that failed to extract, and a plain statement that behaviour change is not inferred.
9. **Measured.** The call-graph engine is compared with the import-level blast radius and `tests_for` on real commit history.

## Non-goals and anti-goals

- No simulation of behaviour and no language-model prediction ("three routes rely on this middleware's behaviour"). Static
  evidence says who calls what and whether a signature changed, not whether behaviour changed. A prose explainer could sit on top later.
- No cross-repository consumers or downstream services: the repository does not record them.
- Not a coverage tool. "A test reaches this symbol" is a call path, not an executed line.
- Anti-goal: a confident "safe to change" or an empty list where the graph is thin. A language with few resolved edges must
  say so in the answer, not return silence.
- Anti-goal: unbounded output. Results are capped, paged and say what was cut.

## Constraints

- Public CLI repo (AGPL). New code in `src/aletheore/`, tests in `src/tests/`, benchmark in `benchmarks/change-impact/`.
- The stored call graph is capped at 150,000 edges and records `truncated`, `failed_languages` and run-wide `stats`
  (`call_sites`, `edges`, `external`, `unresolved`). Per-language unresolved counts are not stored today.
- Edges are resolved-only ("absence of an edge is not evidence that nothing calls a symbol"). Ruby, PHP, Kotlin and Swift
  recall is known to be lower (see the call-edge gap analysis), so the answer states coverage per language.
- Evidence does not record which commit it scanned or whether the tree was dirty. Diff input needs that to know if the scan
  is of the code the diff starts from.
- MCP definition budget is 28,650 characters; a new tool needs a description that fits or a justified budget raise.
- Results use the existing TOON result and paging helpers; output must stay inside the existing size caps.
- No new dependencies, no network.

## Approaches considered

- **A. Compose the existing tools.** One call that runs blast radius, `aletheore_calls` and `tests_for` and merges the lists.
  Cheapest. Weak: import-level reach, file-level tests, no change input, no endpoints, no ranking, three different evidence
  shapes glued together. Rejected: it repackages what exists without answering the question.
- **B. A call-graph engine (chosen).** One module builds an adjacency from the stored call edges, resolves the input to seed
  symbols, walks callers with caps, and joins endpoints, tests and traffic by the same symbol identity. Import-level reach is
  kept as a labelled fallback layer. Every entry resolves to file:line evidence; coverage and unknowns are part of the result.
- **C. Simulate the change.** A model reads the diff and predicts consequences, as in the "codebase simulation" idea.
  Rejected for v1: not evidence-backed, and it is the failure the design warns against. It can be added later as an
  explainer over B's evidence.

## Design

### Inputs

`aletheore impact [PATH] [TARGET ...] [--diff [BASE]] [--depth N] [--limit N]` and
`aletheore_change_impact(target="", diff_base="", depth=3, limit=200)`.

- `TARGET` is a repo-relative file, or `FILE:SYMBOL`. Several may be given.
- `--diff` with no value compares the working tree and index against `HEAD`; with a value it compares `BASE...HEAD`.
- Exactly one of targets or diff is required.

### Seed resolution

- **Symbol:** matched against the call graph's qualified names and the module symbols in evidence.
- **File:** every symbol the file defines, plus the file itself for the import layer.
- **Diff:** each hunk's changed line range against the symbol line ranges in evidence gives modified symbols. Added and
  removed functions are reported as such. Changed lines inside no symbol (module level code, imports) seed the file. A deleted
  file seeds its importers as "import will fail". Renames are followed by git's own rename detection.

### The walk

Breadth-first over caller edges from the seeds. Each reached symbol records its depth, the call site of the hop into it,
and the minimum confidence along the path (`resolved` then `inferred`). Defaults: depth 3, 200 callers; both reported when
hit. Results are grouped by file and ordered by depth, then confidence.

### Joins

- **Endpoints:** a handler recorded in the endpoint evidence is matched to a call-graph symbol; any endpoint whose handler is a
  seed or is reached by the walk is affected. With ingested traces (`trace_evidence`), attach the observed request and error counts.
  Endpoint rows carry `file` and a `handler` name that matches a call-graph symbol for Flask and FastAPI (checked on a sample);
  other frameworks write it differently (Rails `users#show`) or mark it unresolved. Endpoints whose handler cannot be matched
  are listed as "handler not mapped", never dropped, so the answer does not understate the reach.
- **Tests:** callers in test paths are the primary list. `tests_for` candidates not already present follow, labelled by their basis.
  Seeds and reached symbols with no test caller within the depth are listed as untested.
- **Importers:** `dependents` of the changed files, minus files already reached by the walk.
- **Signature change (diff input):** the old function parameters come from the base version of the file, the new from the
  scan or working tree, compared with `signature_diff.is_backward_compatible_change`.

### Scan freshness

The scan records the commit it scanned and whether the working tree was dirty (an additive evidence field). Diff input
maps hunks onto the scanned symbols only when the scan was of the diff's starting point; otherwise the answer says the scan
is of different code and what to run. The same field lets the runtime-error resolver check a trace's commit against the scan.

### Risk

Reasons, not a model. Each fires from a stated condition: many reached callers; a changed public signature; an affected
endpoint with observed traffic; an affected symbol with no test; a file in git hotspots; thin call-graph coverage in a
language involved. Level is the highest reason's tier. Thresholds are the builder's call, written down in the result.

### Output shape

`{changed, callers, importers, endpoints, tests, untested, signature_changes, risk, coverage, limits}`, each list entry with
file:line evidence, `truncated` flags where capped, and `limits` always present.

### Measurement

For commits in repositories already used in the benchmarks (at least three, two languages), seeds come from the commit's
diff against its parent. Ground truth is what the same commit also changed: other source files (callers adapted) and test
files. Compare the engine against the import-level blast radius and `tests_for` on recall, precision and list size.
Commits whose parent cannot be scanned are skipped and counted. Ship by default only if the engine beats both baselines on
precision at equal or better recall for tests, and is not worse on files. This is a proxy: a file changed together with the
seed is not proof it needed to change, and one that did not change may still have been affected.

## Left to the builder

- Module and function names, the result schema, depth and size defaults beyond those above, risk thresholds, ranking.
- How to parse the base version of a file for old parameters (a temporary scan of the blob is one way).
- Whether per-language call-site counts are added to the stored call graph (recommended: it makes coverage per language exact).
- The CLI's text rendering.

## Calls I made (change any of them)

- Call-graph engine, not composition or simulation.
- Diff input is in the first version, with signature changes.
- Test impact is call-path evidence first, import and filename candidates second and labelled.
- Cross-repo consumers and behaviour prediction are out.
- The scan records its commit and dirty flag; diff input depends on it.
- Measured against same-commit co-change, accepted as a proxy.
- Public repo, no new dependencies.

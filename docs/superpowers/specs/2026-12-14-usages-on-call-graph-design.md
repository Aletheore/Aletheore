# `aletheore usages` on the call graph (design)

Status: draft for approval. Branch `feat/usages-on-call-graph`, worktree `~/dev/aletheore-wt-usages`, off `origin/master`.
Part 1 of 2: this document covers approach B. Approach C (a reference graph with non-call edges) is a separate project,
brainstormed after B is measured.

## Intent and why

`aletheore usages <symbol>` is `git grep -w` minus the symbol's own definition. Two functions called `get` in different
files are one list. Scored against SCIP ground truth on same-named symbols, its median precision is 0.7 to 2.7%. Graphify
answers the same question from resolved `calls` edges and wins. Master's call graph (Python precision 99.9 to 100%) already
knows which definition each call site resolves to, and `tests_for` and `change_impact` already read it. `usages` is the one
query still ignoring it.

## Goals

- Per definition of the name, list the call sites the call graph resolved to that definition, each with its source line,
  the calling function and the edge confidence.
- Median precision on the homonym benchmark rises to near the call graph's own precision; recall is reported, never hidden.
- Keep recall where the graph is thin (Kotlin, Swift, C++, decorators, constructors): unresolved textual matches stay
  available, labelled as such.
- Say how far each answer can be trusted, per language, from the graph's own stats.

## Non-goals

- No new edge types (inherits, imports, type uses, value references). That is C.
- No change to call-edge extraction or resolution.
- No change to the scan or to evidence schema.
- No new command; `usages` keeps its name and options.

## Anti-goals

- Precision gained by silently dropping real calls. Anything not resolved is either shown, labelled, or counted.
- Showing an unresolved textual match as if it were a resolved usage, or attributing it to a definition it may not belong to.

## Constraints

- Edges come from `evidence["repository"]["call_graph"]` through `call_edges.store.stored_edges`, as in `tests_for.py`.
- The graph can be absent (`ALETHEORE_NO_CALL_GRAPH`, old scan), `truncated` (150k cap), have `failed_languages`, or have no
  edges for a language. `CallGraphIndex.state()` already classifies this: ok / skipped / unsupported / failed / no-edges.
- Output stays plain text, with the freshness check kept (`_files_changed_since_scan`).
- Today's tests (`src/tests/test_usages.py`) describe behaviour that must still hold where the graph is unavailable.

## Approaches considered

- **A. Edges only.** Best precision, but loses non-call references and unresolved calls; worst in thin-graph languages.
- **B. Edges first, labelled remainder (chosen by the user).** Same precision on the main list; recall kept.
- **C. Reference graph with non-call edges.** Most complete, but an extractor project across 13 languages. Chosen as the
  follow-up, after B has a measured baseline.

## Design (B)

**Selecting definitions.** The argument is a name, or `FILE:SYMBOL` (the form `query calls` uses). A bare name with several
definitions prints one group per definition. `Class.method` is accepted and matched against the edge's qualified callee name.

**Matching edges to a definition.** An edge belongs to a definition when `callee_file` equals its path and either
`callee_line` equals its start line or the qualified callee name equals / ends with `.name` inside that file. Which of the two
is reliable per language is for the builder to check against real edges.

**Per-definition output**, replacing "Used N time(s)":

    Defined: src/a.py:12 (function)
      Resolved calls (7):
      src/b.py:40: x = get(key)          in run_job   [resolved]
      src/c.py:8:  return get(k, d)      in Cache.read [inferred]

`inferred` edges are marked, not hidden. A recursive edge inside the definition's own range is dropped, as today.

**Labelled remainder.** Textual matches (existing `git grep` / plain scan) not covered by a resolved edge line and not inside
a definition range:
- name has exactly one definition in the repo: listed under "Other textual matches (not resolved to a call)", capped;
- name has several definitions: listed too, but in a separate block "textual matches not attributed to any definition",
  capped, because attributing them would be guessing. `--resolved-only` hides the remainder for people who want only the
  clean list. Resolved list plus remainder always covers every hit the old `usages` returned (no recall loss).

**Fallback.** When the definition's language state is not `ok` (no graph, skipped, failed, no edges), that definition is
answered exactly as today and says why, in one line, from `state()`.

**Footer** replaces the current "literal text match" paragraph with: edge source (stored scan, truncated or not), per-language
call-site / resolved / unresolved counts from `stats.by_language`, `failed_languages`, the remaining known gaps (dynamic dispatch,
aliased imports unless resolved, decorators and constructors needing receiver types), and the freshness line.

**Options.** `--exclude` and `--under` apply to both groups as today. `USAGES_MAX_HITS` applies per group.

## Measurement

Add a `usages` precision test to `docs/graphify-head-to-head-2026-12-14/`: 30 homonym symbols on FastAPI and ERPNext,
output of old `usages`, new `usages` and Graphify's resolved `calls`, each scored against the same SCIP truth
(`score_scip.py`). Report median precision and recall for each, plus the labelled remainder's precision separately.
Target (my proposal, not agreed): median precision of the resolved list at least 90%; recall no lower than Graphify on the
same set. If the target is missed, the document records by how much and why.

**Measurement caveat.** Edges from PR 1641 (`exact`) come from the same SCIP index used as ground truth, so their precision
is about 100% by construction and says nothing. The precision test runs on master's `resolved` and `inferred` edges. After
1641 merges, rerun and report recall for both; PR 1641 measured call-site recall of 85.6% (FastAPI) and 99.2% (ERPNext)
against 53.0% and 89.6% on master.

**Known gap (not fixed here).** Calls outside any function (`app = FastAPI()`, module-scope decorators) get no edge in either
engine; about 10% of FastAPI call sites. They only appear in the labelled remainder, and only for names with one definition.
A synthetic `<module>` caller in `call_edges` and `scip/convert.py` would close it; proposed as a separate small PR.

## Acceptance gates (no quality drop; nothing merges if one fails)

1. Call-graph output for FastAPI and ERPNext is byte-identical before and after (this work does not touch extraction).
2. Homonym benchmark: resolved list precision far above old `usages`; resolved + remainder recall at least old `usages` recall.
3. The `<module>` caller is a separate PR and merges only if call-site recall rises and precision and pair-level recall do
   not fall on both repos, rerun before and after.
4. Existing `test_usages.py` behaviour still holds where the graph is unavailable.

## Left to the builder

- The edge-to-definition match rule per language (see above).
- How `Class.method` is looked up in evidence symbols.
- Whether other callers of `usages_report` exist (MCP tool, skills) and need the same output shape; keep them working.
- Test fixtures: homonym functions in two files, a method and a function with one name, a thin-graph language, a missing
  graph, a truncated graph.

## Open (mine, mark if wrong)

- My call: homonym remainders are listed under their own label by default, so recall never falls below today's.
- My call: `exact` edges from PR 1641 will need a one-line mapping once it merges; not handled here.

# `aletheore usages` on the call graph Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aletheore usages` answers from the stored call graph, per definition, and never returns fewer hits than the old grep answer.

**Architecture:** A new module `src/aletheore/usage_edges.py` maps stored edges to definitions. `usages.py` renders one group per definition (resolved calls) plus a labelled remainder of textual matches, and falls back to the old behaviour per definition when the call graph cannot answer. No scan, schema or extractor change.

**Tech Stack:** Python, pytest, typer; existing `call_edges.store.stored_edges` and `tests_for.CallGraphIndex.state`.

**Spec:** `docs/superpowers/specs/2026-12-14-usages-on-call-graph-design.md`

## Global Constraints

- Worktree `~/dev/aletheore-wt-usages`, branch `feat/usages-on-call-graph`, off `origin/master`. Do not touch `call_edges/` extraction, `scip/`, or the evidence schema.
- Output stays plain text; `--exclude`, `--under`, the freshness line and `USAGES_MAX_HITS = 200` (now per group) are kept.
- Resolved list plus remainder must cover every hit the old `usages_report` returned.
- `inferred` edges are shown and marked, never hidden. A user-visible output never names Semgrep/Bearer/Trivy/SCIP (see `feedback-aletheore-name-only`); the confidence word `exact` appears as `exact`.
- Tests must set `ALETHEORE_NO_EXACT_EDGES` if they scan (conftest already does suite-wide).
- Test env: `python3 -m venv $SCRATCH/usagesenv && $SCRATCH/usagesenv/bin/pip install -e src[dev]` where `$SCRATCH=/private/tmp/claude-501/s/193838886750/scratchpad`. The existing `scipenv` points at another worktree, so do not use it for tests.

## Review Focus

1. A method and a free function share a name in one file: each definition gets only its own callers (not merged by name).
2. A call at module scope (no caller function, so no edge) must still show up, in the remainder.
3. Call graph truncated or a language in `failed_languages`: answer falls back for that definition, says why, and never reads as "no usages".
4. Symbol known only in a language with no edges (e.g. `.php` has edges but a `.lua` file has none): textual answer with the reason line.
5. `FILE:SYMBOL` with a path that does not define the symbol, and a `Class.method` that matches nothing: a clear error with the closest names, not an empty answer.

---

### Task 1: Edges to definitions

**Files:**
- Create: `src/aletheore/usage_edges.py`
- Test: `src/tests/test_usage_edges.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class ResolvedSite: path: str; line: int; caller: str; confidence: str`
- Produces: `def resolved_callers(call_graph: dict, definitions: list[tuple[str, str, int, int]]) -> dict[tuple[str, int], list[ResolvedSite]]` — key is `(def_path, def_start_line)`; `definitions` rows are `(path, kind, start_line, end_line)` as `_symbol_definitions` returns them; `call_graph` is `evidence["repository"]["call_graph"]`.
- Produces: `def definition_state(call_graph: dict, path: str) -> str` — `ok | skipped | unsupported | failed | no-edges | truncated`, built on `CallGraphIndex.state`, with `truncated` returned instead of `ok` when `call_graph["truncated"]` is true.

- [ ] **Step 1: Write failing tests** in `test_usage_edges.py` using a hand-built `call_graph` dict (`files`, `edges` rows `[caller_file_idx, caller, line, callee_file_idx, callee, callee_line, 0|1]`, `checked`, `languages`). Tests: `test_edge_goes_to_the_definition_at_its_callee_line` (two defs named `get` in `m.py` at lines 2 and 5, edge to line 5 only appears under `("m.py", 5)`); `test_recursive_edge_inside_own_range_is_dropped`; `test_inferred_confidence_is_kept`; `test_state_truncated_beats_ok`; `test_state_unsupported_for_lua`.
- [ ] **Step 2: Run** `pytest src/tests/test_usage_edges.py -v`; expect ImportError failures.
- [ ] **Step 3: Implement** the three names above in `usage_edges.py`. Match rule: `callee_file == path and callee_line == start_line`; if `callee_line` is 0, fall back to `callee == name` or `callee.endswith("." + name)` inside that file, and only when exactly one definition in that file has that name. Decode edges once with `stored_edges`.
- [ ] **Step 4: Run** the tests; expect PASS.
- [ ] **Step 5: Real-edge check** (not a unit test): scan the two-file example from the design (`m.py` with class `A.get` and function `get`, `n.py` with `from m import get; get(2)`) and print `resolved_callers`; confirm `run -> get` lands on line 5 and nothing lands on line 2. Record the output in the commit body.
- [ ] **Step 6: Commit** `feat: map call graph edges to definitions for usages`.

### Task 2: Per-definition report with labelled remainder and fallback

**Files:**
- Modify: `src/aletheore/usages.py` (`usages_report`, new `_render_group`, new `_remainder`)
- Test: `src/tests/test_usages_graph.py` (reuses `_ev` and `_git_repo` from `test_usages.py`; import them)

**Interfaces:**
- Consumes: `resolved_callers`, `definition_state` (Task 1); existing `_symbol_definitions`, `_git_grep_usages`, `_plain_scan_usages`, `_files_changed_since_scan`.
- Produces: `usages_report(evidence, repo_path, symbol, exclude=None, under=None, resolved_only: bool = False) -> str`.

Output per definition, in this order: `Defined: path:line (kind)`, `  Resolved calls (N):` then `    path:line: <source line>   in <caller>   [resolved|inferred|exact]`, then if any remainder hits `  Textual matches not resolved to a call (M):` (single-definition names) or `Textual matches not attributed to any definition (M):` (homonyms, printed once after all groups). Definitions whose `definition_state` is not `ok` print `  (call graph unavailable for this file: <reason>) Textual matches (K):` and list all non-definition hits, as the old answer did.

- [ ] **Step 1: Write failing tests**, each over a `_git_repo` with a real `call_graph` section in `_ev`: `test_homonym_functions_get_separate_groups` (callers of `f` in `a.py` do not appear under `pkg/b.py:f`); `test_method_and_function_same_name_are_separate`; `test_module_level_call_is_in_the_remainder_not_lost` (Review Focus 2); `test_old_hits_are_all_still_present` (every `path:line` the old implementation returns appears somewhere in the new output, for the three fixtures above); `test_no_call_graph_answers_like_before_with_reason_line`; `test_truncated_graph_falls_back_with_reason` (Review Focus 3); `test_unsupported_language_falls_back` (Review Focus 4); `test_resolved_only_hides_remainder`; `test_inferred_is_marked`; `test_recursion_not_counted`.
- [ ] **Step 2: Run** them; expect FAIL.
- [ ] **Step 3: Implement** in `usages.py`. Remainder = textual hits minus (a) lines already shown as resolved sites for that definition set, minus (b) lines inside any definition range. `USAGES_MAX_HITS` caps each block; truncation lines name the block. `--exclude/--under` filter both resolved sites and remainder, counted in the existing "left out" note.
- [ ] **Step 4: Update the footer**: edge source (`stored scan` or `stored scan, truncated`), per-language `call_sites/edges/unresolved` from `stats.by_language` for languages that appear in the answer, `failed_languages` if any, the known gaps (module-level calls, dynamic dispatch, calls needing receiver types, aliased imports not resolved), and the freshness line unchanged.
- [ ] **Step 5: Run** `pytest src/tests/test_usages.py src/tests/test_usages_graph.py -v`. Existing tests that assumed one merged list (`test_multiple_definitions_with_the_same_name_are_all_listed`, the CLI end-to-end one) may need their assertions adjusted to the grouped shape; keep their intent, and note each change in the commit body. Expect PASS.
- [ ] **Step 6: Commit** `feat: usages answers per definition from the call graph`.

### Task 3: Selectors and CLI

**Files:**
- Modify: `src/aletheore/usages.py` (`usages_report` symbol parsing, `_known_symbol_names` unchanged), `src/aletheore/cli.py:3220-3240`
- Test: `src/tests/test_usages_graph.py`, `src/tests/test_cli_json.py` only if it asserts on `usages` text

**Interfaces:**
- Produces: `def parse_selector(symbol: str) -> tuple[str | None, str | None, str]` returning `(file, qualifier, name)` for `name`, `file:name`, `Class.name`, `file:Class.name`.
- `usages_report` filters `defs` by `file` and by qualifier (a definition qualifies when an edge or the evidence's own class range shows it inside class `qualifier`; use class `start_line..end_line` from evidence).

- [ ] **Step 1: Write failing tests**: `test_file_selector_picks_one_definition`; `test_class_method_selector`; `test_selector_with_wrong_file_errors_with_closest` and `test_class_method_matching_nothing_errors` (Review Focus 5); `test_cli_resolved_only_flag`.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** `parse_selector`, wire it into `usages_report`, add `--resolved-only` to the CLI command and its help text (`usages` help string mentions `FILE:SYMBOL`). Windows paths contain `:`; split on the last `:` only when the left side exists in evidence modules.
- [ ] **Step 4: Run** `pytest src/tests/test_usages.py src/tests/test_usages_graph.py src/tests/test_usage_edges.py -v`; expect PASS.
- [ ] **Step 5: Commit** `feat: FILE:SYMBOL and Class.method selectors for usages`.

### Task 4: Benchmark and gates

**Files:**
- Create: `docs/graphify-head-to-head-2026-12-14/usages_precision.py` (this folder is untracked in `/Users/arihantkaul/Aletheore`; its `score_scip.py`, `compare.py`, `run_ours.sh` hold the SCIP loading and repo paths; read them first and import or copy what you need, do not edit them)
- Create: `docs/graphify-head-to-head-2026-12-14/USAGES-RESULTS.md`

**Interfaces:**
- Produces: `python usages_precision.py --repo <path> --scip <index> --n 30 --out <json>` printing, per symbol, `{symbol, defs, old: {precision, recall}, new_resolved: {...}, new_all: {...}, graphify: {...}}` and medians.

- [ ] **Step 1: Pick the symbols**: 30 names defined in two or more files (homonyms) per repo (FastAPI, ERPNext), non-test code, fixed seed, list saved in the results file.
- [ ] **Step 2: Truth and scoring**: for each (definition, symbol), true usages = SCIP reference occurrences of that definition's symbol id, as `score_scip.py` loads them. Score by `(path, line)`: old = all lines `usages` printed; new_resolved = resolved lines only; new_all = resolved + remainder. Graphify = its resolved `calls` edges into that definition, if its output exists locally (see `run_ours.sh`/README for where); otherwise mark `n/a` rather than skipping the run.
- [ ] **Step 3: Gate 1 — frozen call graph**: run `run_ours.sh` (or `map_call_graph`) on both repos on `origin/master` and on this branch; the sorted edge lists must be byte-identical (`cmp`). Record the command and result.
- [ ] **Step 4: Gate 2 — homonym benchmark**: new_resolved median precision far above old; new_all median recall >= old median recall (per symbol, never below on any symbol by more than 0 hits; list any exceptions). Run on master's `resolved`/`inferred` edges only; do not score `exact` edges (circular, see design).
- [ ] **Step 5: Write `USAGES-RESULTS.md`**: both medians per repo for old, new_resolved, new_all and Graphify, per-symbol table, gate outcomes, and anything that missed the 90% precision target with the reason. If a gate fails, stop and report; do not merge.
- [ ] **Step 6: Commit** the script and results (`docs: usages precision benchmark and results`).

### Task 5: Full check and PR

- [ ] **Step 1:** Run the targeted tests plus `pytest src/tests -k "usages or usage_edges or call_edges or tests_for or change_impact" -v`; expect PASS. Do not run the full suite (about 1 h, see `private-repo-local-test-recipe` for the serial recipe if wanted later).
- [ ] **Step 2:** `ruff check src/aletheore/usages.py src/aletheore/usage_edges.py` clean.
- [ ] **Step 3:** Push the branch and open a PR against the public repo `Aletheore/Aletheore` master only if the user asks; otherwise report results and stop.

## Self-review notes

Spec coverage: per-definition groups (T2), selectors (T3), remainder and union recall (T2), fallback and footer (T2), measurement and gates (T4), module-level gap and `<module>` PR (documented in footer, not built, by design), caveat on `exact` scoring (T4 step 4). Types: `resolved_callers` key `(path, start_line)` is the same key Task 2 reads.

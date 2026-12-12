# Change Impact Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `aletheore impact` and the `aletheore_change_impact` MCP tool: from a symbol, a file or a diff, return the transitive callers, affected endpoints, tests, untested symbols, signature changes, a risk summary and the call graph's own coverage, every entry with file:line evidence.

**Architecture:** One module, `change_impact.py`, builds a caller index from the stored call edges, resolves the input to seed symbols, walks callers breadth-first with caps, then joins endpoints, tests, importers and traffic by the same `(file, qualified name)` identity. Two prerequisites land first: per-language call-graph stats and a scan commit/dirty record in the evidence. A benchmark measures it against the import-level blast radius and `tests_for` on real commits.

**Tech Stack:** Python 3.11+, pytest, existing `typer` CLI and `MCPServer`, `git` through `git_exec.git_executable()`.

**Spec:** `docs/superpowers/specs/2026-12-11-change-impact-design.md`.

## Global Constraints

- Public AGPL repo. No new dependencies. No network except the benchmark's repository fetch script.
- Every `git` call uses `git_executable()` (absolute path) and carries a `# nosec B603 - ...` comment with a reason; every `import subprocess` carries `# nosec B404 - ...`. The repo's static-analysis gate fails on bare subprocess use.
- Every `read_text`/`write_text`/`subprocess.run(text=True)` names `encoding="utf-8"` (a portability test enforces it, and the Windows jobs decode with the legacy codepage).
- A ref or commit from the user is refused if it is empty, starts with `-`, or holds whitespace or NUL, before it reaches a git argument list.
- A call-graph symbol missing, or an edge cap hit, is reported as "no callers known" with the coverage numbers. It is never an empty "no impact".
- Output is capped and says what was cut: `callers` 200, `depth` 3 by default, every capped list carries `total_*` and `truncated`.
- Evidence schema changes follow `docs/AIR-SCHEMA.md`: bump the minor, update the fingerprint test, record the change.
- MCP: the full-profile definition budget is `FULL_PROFILE_DEFINITION_CHAR_BUDGET` in `tests/test_mcp_server.py`; a new tool must fit or raise it by the minimum with a one-line reason. Tool-count assertions change by one.
- Commit messages end with the attribution line given in the session.

## Review Focus

- A diff that touches a function with no call edges (new, renamed, removed, or just never called): result says "no callers known" plus coverage, never an empty success. (Task 5, Task 9)
- Recursion and mutual calls (A calls B calls A): the walk terminates and lists each symbol once. (Task 5)
- A central function with thousands of callers: capped, `total_found` exact, `truncated` true, result well under the output size cap. (Task 5)
- A scan of different code than the diff starts from (stale scan, edits after the scan): the answer warns and names what to run; it does not map lines onto the wrong symbols. (Task 4)
- Deleted and renamed files, binary or non-source files in the diff, an empty diff, and a path or symbol the evidence does not know: clear message or listed as such, never a traceback. (Tasks 3, 4, 9)

---

### Task 1: Per-language call-graph stats, and the stale "Ruby and PHP not covered" text

**Files:**
- Modify: `src/aletheore/call_edges/model.py`, `src/aletheore/call_edges/__init__.py`, `src/aletheore/call_edges/store.py`, `src/aletheore/call_edges/query.py` (the `note`), `docs/AIR-SCHEMA.md` (the 0.10.0 row says Ruby and PHP are not covered)
- Test: `src/tests/test_call_edges_stats.py`

**Interfaces:**
- Produces: `CallGraph.by_language: dict[str, dict[str, int]]`, keys `call_sites`, `edges`, `external`, `unresolved` per extractor language name (`"python"`, `"typescript"` covers JS, ...). `map_call_graph(...)["stats"]["by_language"]` carries it. `stats` is an unconstrained object in the schema, so no schema change.

- [ ] **Step 1: Write failing tests** on a tmp repo with a Python file and a Go file: `test_by_language_counts_sum_to_the_totals` (sums of each key equal `stats["call_sites"]`, `edges`, `external`, `unresolved`), `test_by_language_lists_only_languages_present`, `test_a_failing_extractor_is_listed_in_failed_languages_and_has_no_by_language_row` (monkeypatch one `extract_*` to raise), `test_find_calls_note_names_ruby_and_php_as_covered` (assert "Ruby" and "PHP" are in the covered part of the note).
- [ ] **Step 2: Run** `pytest src/tests/test_call_edges_stats.py -v` from the repo root. Expected: FAIL.
- [ ] **Step 3: Implement.** In `_build`, around each `extract(...)` call take `call_sites`, `unresolved`, `external` and `len(graph.edges)` before and after and add the deltas to `graph.by_language[language]`. `map_call_graph` copies it into `stats["by_language"]`. Correct the `note` in `find_calls` and the 0.10.0 row in `docs/AIR-SCHEMA.md` to list Ruby and PHP as covered.
- [ ] **Step 4: Run** the new tests and `pytest src/tests -k "call_edge or call_graph" -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: per-language call-graph stats`.

### Task 2: Record the scanned commit and dirty flag in the evidence (schema 0.11.0)

**Files:**
- Create: `src/aletheore/scan_state.py`
- Modify: `src/aletheore/evidence.py` (assembly near `"scanned_at"`; `EVIDENCE_VERSION`; `_READABLE_EARLIER_MINORS`), `src/aletheore/air_schema.py`, `schemas/air.schema.json`, `docs/AIR-SCHEMA.md`
- Test: `src/tests/test_scan_state.py`, `src/tests/test_air_schema.py` (constants)

**Interfaces:**
- Produces: `scan_state(repo_path: Path) -> dict` returning `{"commit": str | None, "dirty": bool | None}` (`None`s when not a git repo or git fails). Evidence gains an optional top-level `scan_state` with those two keys. `dirty` ignores the `.aletheore/` directory.

- [ ] **Step 1: Write failing tests:** `test_commit_and_clean_in_a_fresh_repo`, `test_dirty_after_an_edit_and_after_an_untracked_source_file`, `test_aletheore_directory_alone_is_not_dirty`, `test_not_a_git_repo_returns_none_values`, `test_scan_repository_writes_scan_state`, `test_evidence_without_scan_state_still_validates_and_loads` (an air.json of the previous minor).
- [ ] **Step 2: Run** `pytest src/tests/test_scan_state.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `scan_state`** with `git rev-parse HEAD` and `git status --porcelain -- . ':!.aletheore'` via `git_executable()`. Add the optional `scan_state` object to `air_schema.py` the way `cli_version` was added (declared, not required). Bump `EVIDENCE_VERSION` to `0.11.0` and add `(0, 10)` to the readable earlier minors for `(0, 11)`. Regenerate `schemas/air.schema.json` as `docs/AIR-SCHEMA.md` describes. Update `EXPECTED_SCHEMA_FINGERPRINT` and `EXPECTED_EVIDENCE_VERSION` in `test_air_schema.py` and add the `0.11.0` row to `docs/AIR-SCHEMA.md`.
- [ ] **Step 4: Run** `pytest src/tests/test_scan_state.py src/tests/test_air_schema.py -q`, then `pytest src/tests -q -x -k "evidence or scan or schema or cache"`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: record the scanned commit and whether the tree was dirty`.

### Task 3: Diff parsing

**Files:**
- Create: `src/aletheore/diff_symbols.py`
- Test: `src/tests/test_diff_symbols.py`

**Interfaces:**
- Produces: `Hunk(old_start: int, old_len: int, new_start: int, new_len: int)` and `FileChange(path: str, old_path: str | None, status: str, hunks: list[Hunk])` dataclasses, `status` in `"modified" | "added" | "deleted" | "renamed"`; `parse_unified_diff(text: str) -> list[FileChange]`; `git_diff_text(repo: Path, base: str | None) -> str` (working tree and index against `HEAD` when `base` is `None`, else `BASE...HEAD`; `-U0 --no-color --find-renames`); `class DiffError(ValueError)`.

- [ ] **Step 1: Write failing tests:** `test_modified_file_hunks` (`@@ -10,2 +10,3 @@` gives `Hunk(10, 2, 10, 3)`; a hunk with no count means length 1; `-5,0` is a pure insertion), `test_added_deleted_and_renamed_files` (rename with `similarity index` and `rename from/to`), `test_binary_and_mode_only_changes_are_skipped`, `test_empty_diff_gives_no_changes`, `test_git_diff_text_against_head_and_against_a_base` (real tmp repo), `test_ref_that_looks_like_an_option_is_refused` for `--output=x`, `-1`, `a b`, `""`, and `test_unknown_ref_raises_diff_error`.
- [ ] **Step 2: Run** `pytest src/tests/test_diff_symbols.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both functions; validate `base` before it reaches git, and surface a non-zero git exit as `DiffError` with git's message.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: parse unified diffs into changed files and hunks`.

### Task 4: Seed resolution and which side of the diff the scan describes

**Files:**
- Create: `src/aletheore/change_impact.py` (this task adds the seed part)
- Test: `src/tests/test_change_impact_seeds.py`

**Interfaces:**
- Consumes: `FileChange`/`Hunk` (Task 3), the evidence modules (`symbols.functions[*]` with `name`, `start_line`, `end_line`) and `scan_state` (Task 2).
- Produces:
  - `Seed(file: str, symbol: str | None, qual: str | None, kind: str, lines: tuple[int, int] | None)`, `kind` in `"symbol" | "file" | "modified" | "removed" | "new_code"`.
  - `scan_side(evidence: dict, repo: Path, change: FileChange, base_commit: str | None) -> str` returning `"old"`, `"new"` or `"stale"`. `"old"`: the scan is of the diff's starting code (scan commit equals the resolved base commit and the file was not modified after `scanned_at`). `"new"`: the file was not modified after `scanned_at` and the scan was dirty or later. `"stale"`: neither can be shown (no `scan_state`, or the commit differs).
  - `resolve_seeds(evidence: dict, repo: Path, *, targets: Sequence[str] = (), changes: Sequence[FileChange] | None = None, base_commit: str | None = None) -> tuple[list[Seed], list[str]]` (seeds, warnings).
  - `qual` is filled from the call index in Task 5; here it is `None`.

- [ ] **Step 1: Write failing tests** with a hand-built evidence dict: `test_file_target_seeds_every_function_in_it_and_the_file`, `test_file_symbol_target_matches_a_bare_or_qualified_name`, `test_unknown_file_or_symbol_is_an_error_naming_it`, `test_hunk_inside_a_function_seeds_it_as_modified` (old side), `test_hunk_on_the_new_side_when_the_scan_is_of_the_new_code`, `test_lines_outside_any_function_seed_the_file_as_new_code`, `test_deleted_file_seeds_removed_symbols_and_the_file`, `test_renamed_file_uses_the_old_path_for_old_side_lookups`, `test_stale_scan_gives_a_warning_and_no_guessed_symbols` (names `aletheore scan`), `test_non_source_files_in_the_diff_are_ignored`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact_seeds.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the three items. Match a hunk's range to the innermost function whose `[start_line, end_line]` overlaps it, using old-side numbers for `"old"` and new-side for `"new"`. `FILE:SYMBOL` accepts `Class.method` and the bare method name; ambiguity is listed as an error with the candidates.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: resolve change-impact seeds from targets and diffs`.

### Task 5: The caller index and the walk

**Files:**
- Modify: `src/aletheore/change_impact.py`
- Test: `src/tests/test_change_impact_walk.py`

**Interfaces:**
- Consumes: `Seed` (Task 4), `call_edges.store.stored_edges`.
- Produces:
  - `CallIndex.from_evidence(evidence: dict) -> CallIndex` with `callers_of(file: str, qual: str) -> list[dict]` (each `{caller_file, caller, line, confidence}`), `qual_at(file: str, line: int) -> str | None` (the callee name whose definition line is `line`), `.truncated: bool`, `.available: bool`, `.languages: list[str]`.
  - `attach_quals(seeds: list[Seed], index: CallIndex, evidence: dict) -> list[Seed]` filling `qual` by the function's `start_line` through `qual_at`, falling back to the bare name.
  - `walk_callers(index: CallIndex, seeds: Sequence[Seed], *, depth: int = 3, limit: int = 200) -> dict` returning `{"callers": [{"file", "symbol", "depth", "call_site", "via", "confidence"}], "total_found": int, "truncated": bool, "depth_reached": int}`. `confidence` is the weakest along the path (`"resolved"` before `"inferred"`); `call_site` is `file:line` of the call.

- [ ] **Step 1: Write failing tests** with synthetic edges: `test_chain_a_b_c_reports_depths_and_call_sites`, `test_cycle_terminates_and_lists_each_symbol_once`, `test_weakest_confidence_along_the_path_wins`, `test_depth_cap_stops_the_walk_and_reports_depth_reached`, `test_limit_caps_the_list_but_total_found_is_exact_and_truncated_is_true`, `test_two_seeds_attribute_each_caller_to_the_nearest_seed`, `test_symbol_with_no_edges_gives_empty_callers_without_error`, `test_missing_call_graph_section_sets_available_false`, `test_qual_at_matches_by_definition_line_for_a_method`, `test_ten_thousand_callers_stay_within_the_limit_and_run_fast`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact_walk.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Build `callers_of` as a dict keyed `(callee_file, callee)`; `qual_at` keyed `(callee_file, callee_line)`. BFS with a visited set; order results by depth, then confidence, then file and call site.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: walk callers transitively over the stored call graph`.

### Task 6: Endpoints, tests, importers

**Files:**
- Modify: `src/aletheore/change_impact.py`
- Test: `src/tests/test_change_impact_joins.py`

**Interfaces:**
- Consumes: walk result and seeds (Task 5); `trace_evidence.query.traffic_for_endpoint(stored, evidence, evidence_path)` and `trace_evidence.store.load(repo)`; `tests_for.candidate_tests(evidence, target, repo_path) -> (direct_or_transitive, naming)` and `tests_for._is_test_path`; `dependents.dependents_of(evidence, target)`.
- Produces:
  - `affected_endpoints(evidence: dict, repo: Path, seeds: Sequence[Seed], walk: dict) -> list[dict]`: `{method, path, file, handler, via: "changed" | "caller", depth, observed_traffic | None}`; endpoints with an unresolved or unmatched handler appear as `{"handler_mapped": False, ...}`.
  - `affected_tests(evidence: dict, repo: Path, seeds: Sequence[Seed], walk: dict) -> dict`: `{"by_call_path": [{file, symbol, depth}], "candidates": [{file, basis}], "untested": [{file, symbol}]}` where call-path tests are callers whose file is a test path, and candidates are `tests_for` results not already listed.
  - `importers_not_reached(evidence: dict, files: set[str], walk: dict) -> list[dict]` (`{file, basis: "imports a changed file; not shown to call it"}`).

- [ ] **Step 1: Write failing tests:** `test_endpoint_whose_handler_is_a_seed_is_affected` and `test_endpoint_reached_through_a_caller_chain` (Flask-shaped rows `{"file": "app/main.py", "handler": "get_order"}` against a call chain `get_order -> total`), `test_class_style_handler_matches_a_qualified_name`, `test_unmapped_handler_is_listed_not_dropped`, `test_observed_traffic_is_attached_when_traces_were_ingested` (monkeypatch `load` and `traffic_for_endpoint`), `test_no_traces_means_no_observed_traffic_key_value`, `test_tests_by_call_path_use_test_paths_for_py_go_and_spec_ts` (`test_x.py`, `x_test.go`, `x.spec.ts`), `test_candidates_exclude_tests_already_found_by_call_path`, `test_untested_lists_seeds_and_reached_symbols_without_a_test_caller`, `test_importers_exclude_files_already_reached`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact_joins.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the three functions. A handler matches `qual` when equal, or `qual` ends with `"." + handler`, in the same file. `untested` considers seeds and reached symbols not in a test path.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: join endpoints, tests and importers to the caller walk`.

### Task 7: Signature changes from a diff

**Files:**
- Modify: `src/aletheore/change_impact.py`
- Test: `src/tests/test_change_impact_signatures.py`

**Interfaces:**
- Consumes: `FileChange` (Task 3), `scanner.graph.build_module_graph(repo_path) -> (modules, ...)`, `signature_diff.find_changed_signatures(old_evidence, new_evidence)`.
- Produces: `signature_changes(repo: Path, changes: Sequence[FileChange], base_ref: str | None) -> tuple[list[dict], int]`: the entries `{file, function, old_params, new_params, backward_compatible: False}` for functions whose parameters changed incompatibly, and the number of changed files that could not be compared (unparseable, binary, added or deleted). The old file text is `git show <base or HEAD>:<old_path>`; both versions are written to two temp directories at the same relative path and parsed with `build_module_graph`; changed files only.

- [ ] **Step 1: Write failing tests** in a real tmp git repo: `test_added_required_parameter_is_reported`, `test_added_optional_parameter_is_not_reported` (the existing compatible rule), `test_renamed_parameter_is_reported`, `test_function_added_or_removed_is_not_a_signature_change`, `test_file_added_or_deleted_is_skipped`, `test_unparseable_old_version_gives_no_entry_no_exception_and_a_skipped_count`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact_signatures.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** with temp directories cleaned up in a `finally`; `git show` through `git_executable()` with the validated ref; a file that fails to parse adds one to the returned skipped count and nothing else (Task 9 puts "N changed files could not be compared for signature changes" in `limits` when it is above zero).
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: report incompatible signature changes in a diff`.

### Task 8: Risk and coverage

**Files:**
- Modify: `src/aletheore/change_impact.py`
- Test: `src/tests/test_change_impact_risk.py`

**Interfaces:**
- Produces:
  - `coverage_summary(evidence: dict, languages: Sequence[str]) -> dict`: `{"call_graph_available", "edges", "unresolved", "external", "truncated", "failed_languages", "by_language": {lang: {"edges", "unresolved", "resolved_rate"}}, "warnings": [str]}`. A language with a `resolved_rate` below `0.5`, a truncated graph or a failed language adds a warning.
  - `risk_summary(result: dict, evidence: dict) -> dict`: `{"level": "low" | "medium" | "high", "reasons": [{"tier", "text"}], "thresholds": {...}}`. Reasons: callers over 20 (medium) or 100 (high); an incompatible signature change (high); an affected endpoint with observed traffic (high); an affected symbol with no test (medium); a changed file in `git.hotspots` (medium); thin call-graph coverage in an involved language (medium); the call graph unavailable (medium). Level is the highest tier; the thresholds are returned.

- [ ] **Step 1: Write failing tests:** one per reason (`test_many_callers_is_medium_then_high`, `test_incompatible_signature_is_high`, `test_endpoint_with_traffic_is_high`, `test_untested_symbol_is_medium`, `test_hotspot_file_is_medium`, `test_low_resolved_rate_adds_a_coverage_warning_and_a_medium_reason`), `test_no_reasons_is_low_and_still_lists_thresholds`, `test_coverage_with_failed_languages_and_truncation_warns`, `test_missing_call_graph_reports_unavailable_not_zero_edges`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact_risk.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both functions as pure functions over the result dict and evidence.
- [ ] **Step 4: Run tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: explainable risk and call-graph coverage for change impact`.

### Task 9: The orchestrator

**Files:**
- Modify: `src/aletheore/change_impact.py`
- Test: `src/tests/test_change_impact.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `change_impact(evidence: dict, repo: Path, *, targets: Sequence[str] = (), changes: Sequence[FileChange] | None = None, base_ref: str | None = None, depth: int = 3, limit: int = 200) -> dict` returning `{"changed": [Seed dicts], "callers": {...walk...}, "importers": [...], "endpoints": [...], "tests": {...}, "signature_changes": [...], "risk": {...}, "coverage": {...}, "limits": [str]}`. `limits` always holds "static evidence: behaviour change is not inferred; absence of a caller is not proof there is none". Raises `ImpactError(ValueError)` for neither targets nor changes, both given, or an unknown target.

- [ ] **Step 1: Write failing tests** on a tmp Python repo with `app/main.py` (Flask-style endpoint calling `svc.total`), `app/svc.py`, `tests/test_svc.py` that calls `total`, scanned with the real scanner: `test_symbol_target_lists_the_endpoint_and_the_test`, `test_file_target_lists_importers_not_reached`, `test_diff_target_from_real_git_changes_reports_modified_symbol_callers`, `test_diff_with_an_incompatible_signature_is_high_risk`, `test_function_with_no_call_edges_says_no_callers_known_with_coverage`, `test_neither_or_both_inputs_raise_impact_error`, `test_unknown_target_raises_impact_error_naming_it`, `test_empty_diff_returns_a_clear_message_not_an_error`, `test_stale_scan_adds_a_warning_and_limits_entry`, `test_result_is_json_serialisable_and_limits_is_always_present`.
- [ ] **Step 2: Run** `pytest src/tests/test_change_impact.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `change_impact`** composing Tasks 4 to 8 in that order; `limits` and `coverage.warnings` merge every seed, walk and scan warning, and the skipped count from `signature_changes`.
- [ ] **Step 4: Run** `pytest src/tests/test_change_impact*.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: change impact for symbols, files and diffs`.

### Task 10: CLI command, MCP tool, guidance and docs

**Files:**
- Modify: `src/aletheore/cli.py` (a new `impact` command beside `runtime-error`/`ingest-traces`: command summary list, `_COMMAND_GROUPS` "Scan and explore", the argument-help dict), `src/aletheore/mcp_server.py` (`_register_change_impact_tool` beside the other registrations; one sentence in `SERVER_INSTRUCTIONS`), `src/aletheore/mcp_arguments.py`, `src/README.md`
- Test: `src/tests/test_change_impact_cli.py`, `src/tests/test_mcp_server.py`, `src/tests/test_mcp_instructions.py`, `src/tests/test_dashboard.py` (tool count)

**Interfaces:**
- Consumes: `change_impact`, `git_diff_text`, `parse_unified_diff`, `DiffError`, `ImpactError`, `load_evidence`.
- Produces: `aletheore impact [PATH] [TARGET ...] [--diff [BASE]] [--depth N] [--limit N] [--json]`, readable text by default (changed, callers by depth, endpoints, tests, untested, signature changes, risk with reasons, coverage warnings, limits), `--json` the raw result; exit 1 on `DiffError`, `ImpactError` or no scan. MCP `aletheore_change_impact(target: str = "", diff_base: str = "", depth: int = 3, limit: int = 200)` returning the dict through `_toon_result`, errors through `_error_result`. `diff_base` of `"HEAD"` or `"working"` means the working tree against `HEAD`.

- [ ] **Step 1: Write failing tests:** CLI `test_impact_for_a_symbol_prints_callers_and_endpoint`, `test_impact_diff_reads_the_working_tree`, `test_impact_json_is_valid_json`, `test_impact_exit_1_without_a_scan_and_for_an_unknown_target_and_a_bad_ref`; MCP `test_aletheore_change_impact_returns_callers_for_a_symbol`, `test_aletheore_change_impact_reports_errors_as_tool_errors`; guidance `test_full_guidance_mentions_the_change_impact_tool_and_when_to_call_it` (before editing a function or reviewing a diff, to see callers, endpoints and tests; names the limit that it does not infer behaviour); update the tool-count assertions, `TARGET_SWEEP_CASES` and the dashboard tool count by one.
- [ ] **Step 2: Run** the new tests. Expected: FAIL.
- [ ] **Step 3: Implement** the command, the tool and the instruction sentence (stack-trace style: say when to call and what the answer's limits are). If `test_full_profile_definitions_stay_within_budget` fails, shorten the description first, then raise the budget by the minimum with a comment giving the measured size.
- [ ] **Step 4: Run** `pytest src/tests/test_change_impact_cli.py src/tests/test_mcp_server.py src/tests/test_mcp_instructions.py src/tests/test_mcp_budget.py src/tests/test_dashboard.py src/tests/test_cli_presentation.py src/tests/test_cli_portability.py -q`, then the full suite `pytest src/tests -q`. Expected: PASS.
- [ ] **Step 5: Document** the command and the tool in `src/README.md` (inputs, what each section means, the limits), then commit `feat: aletheore impact and the aletheore_change_impact tool`.

### Task 11: Benchmark on real commits

**Files:**
- Create: `benchmarks/change-impact/bench.py`, `benchmarks/change-impact/fetch_repos.sh`, `benchmarks/change-impact/RESULTS.md`
- Test: `benchmarks/change-impact/test_bench_scoring.py` (scoring on hand-built inputs, run by `pytest`)

**Interfaces:**
- Consumes: `change_impact`, `parse_unified_diff`, `find_blast_radius`, `tests_for.candidate_tests`.
- Produces: `python benchmarks/change-impact/bench.py --repos-dir DIR [--per-repo N] [--json OUT]`. For each sampled non-merge commit C touching 1 to 30 source files with a changed function: check out `C^` in a throwaway worktree, scan it, call `change_impact` with the commit's diff, and compare with the same commit's other changed source files and test files. Baselines: the union of `find_blast_radius(...)` dependents and `candidate_tests(...)` per changed file. Reports per repo and language: recall, precision and mean list size for files and for tests, commits skipped and why, and engine versus baselines.

- [ ] **Step 1: Write failing scoring tests:** `test_precision_and_recall_on_hand_built_sets`, `test_empty_prediction_scores_zero_recall_not_a_division_error`, `test_seed_files_are_excluded_from_ground_truth`, `test_non_source_files_are_not_ground_truth`.
- [ ] **Step 2: Run** `pytest benchmarks/change-impact/test_bench_scoring.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** scoring helpers, the commit sampler (deterministic seed), the worktree handling (cleaned in a `finally`), and `fetch_repos.sh` (shallow-but-sufficient clones: at least `--per-repo` x 2 commits of history) for at least three repositories in two languages. Defaults to start from: Flask and requests (Python) and cobra (Go); confirm each builds a call graph with a non-trivial edge count before relying on it, and say so in `RESULTS.md`.
- [ ] **Step 4: Run** the scoring tests, then the benchmark on the three repositories. Expected: tests PASS; the benchmark prints the table.
- [ ] **Step 5: Write `RESULTS.md`** with the table, the skipped-commit counts, the proxy caveat from the spec, the decision rule (ship by default only if precision on tests beats both baselines at equal or better recall, and files are not worse), and anything that contradicts the design. Commit `bench: change impact against blast radius and tests_for on real commits`.

---

## Self-review notes

- Spec coverage: goals 1 and 2 (inputs, transitive callers): Tasks 4, 5, 9; 3 (importers): Task 6; 4 (endpoints, traffic): Task 6; 5 (tests, untested): Task 6; 6 (signatures): Task 7; 7 (risk): Task 8; 8 (coverage, limits): Tasks 1, 8, 9; 9 (measurement): Task 11. Scan commit/dirty record and per-language stats from the spec's "left to the builder" and recommendation: Tasks 2 and 1.
- Types: `Seed`, `FileChange`, `Hunk`, `CallIndex`, `walk_callers`, `change_impact` are named identically across tasks. `qual` is `None` after Task 4 and filled in Task 5 by `attach_quals`; Task 9 calls both in that order.
- Order of landing: this branch is cut from master without PR #1594 (`runtime-error`). Both change the MCP tool count, the definition budget, `cli.py` command lists and `src/README.md`; whichever merges second must rebase and re-run Task 10's count and budget assertions. After #1594 lands, the runtime-error resolver can read `scan_state` (Task 2) to compare a trace's `--commit` with the scan; that is not in this plan.
- Not in this plan: the agent skill, the agent A/B measurement, Ruby and PHP call-graph recall work, cross-repository consumers.

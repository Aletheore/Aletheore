# SCIP Exact Edges Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Aletheore's call graph use SCIP indexes (compiler-grade edges) where they exist, with tree-sitter edges kept everywhere else.

**Architecture:** A new `src/aletheore/scip/` package reads a `.scip` file (hand-written protobuf wire reader), converts references into `CallEdge`s, validates each document against the checkout, and replaces tree-sitter edges file by file. `map_call_graph` gains an optional `scip_paths`. Stage 1 is import only; stage 2 (gated on stage 1 measurement) adds local auto-run of indexers.

**Tech Stack:** Python, pytest, typer CLI, no new runtime dependency.

**Spec:** `docs/superpowers/specs/2026-12-14-scip-exact-edges-design.md`

## Global Constraints

- Work in a new worktree off `origin/master` (this branch has no `call_edges/`): `git worktree add ~/dev/aletheore-wt-scip -b feat/scip-exact-edges origin/master`. Run tests only for touched files; the full suite takes about 1h.
- No new runtime dependency. Reader is hand-written protobuf wire decoding.
- With no SCIP input, scan output is identical to today (same `call_graph` JSON except `version`, see Task 4).
- A bad index never fails a scan: every SCIP problem degrades to tree-sitter plus a note in `call_graph["scip"]`.
- Merge is per file: a file covered by an accepted SCIP document uses only SCIP edges; every other file keeps tree-sitter edges. No edge-by-edge blending.
- Auto-run (stage 2) is opt-in, local CLI only, never on the hosted worker, never writes inside the repo.
- User-facing findings stay Aletheore-branded; only the `--scip` flag, docs and the coverage line name SCIP.
- Do not commit unless the user asked; the plan's commit steps are for the executor once authorized.
- Attribution on commits: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- A truncated or random-bytes `.scip` file: scan completes, tree-sitter edges intact, note says unreadable. (Task 1, Task 5)
- An index built from another checkout (paths missing, ranges beyond file length): those documents rejected with reason, others still used. (Task 3)
- UTF-16 `position_encoding` on a line with non-ASCII text: edge `col` matches the real character, not a shifted one. (Task 1)
- Indexer output with `kind` unset on methods: still produce edges using the `().` descriptor suffix. (Task 2)
- `confidence == "exact"` reaching `change_impact` or `tests_for`: no KeyError and exact ranks as the strongest. (Task 4)

## File Structure

- Create `src/aletheore/scip/__init__.py`: public re-exports.
- Create `src/aletheore/scip/reader.py`: wire decoding, dataclasses.
- Create `src/aletheore/scip/convert.py`: index to `CallEdge`s.
- Create `src/aletheore/scip/validate.py`: per-document checks against the checkout.
- Create `src/aletheore/scip/merge.py`: per-file merge and the `scip` evidence object.
- Create `src/aletheore/scip/run.py` (stage 2): indexer detection and execution.
- Modify `src/aletheore/call_edges/store.py`, `src/aletheore/change_impact.py`, `src/aletheore/tests_for.py`, `src/aletheore/call_edges/query.py`, `src/aletheore/air_schema.py`, `src/aletheore/evidence.py` (`scan_repository`), `src/aletheore/cli.py` (`scan`), `src/aletheore/repo_config.py`.
- Tests under `src/tests/`: `scip_fixture.py` (encoder helper), `test_scip_reader.py`, `test_scip_convert.py`, `test_scip_merge.py`, `test_scip_confidence.py`, `test_scip_scan.py`, `test_scip_run.py`.

---

## Stage 1: import

### Task 1: Wire reader

**Files:**
- Create: `src/aletheore/scip/__init__.py`, `src/aletheore/scip/reader.py`, `src/tests/scip_fixture.py`
- Test: `src/tests/test_scip_reader.py`

**Interfaces:**
- Produces (in `reader.py`):
  - `@dataclass Occurrence: line: int; col: int; end_line: int; end_col: int; symbol: str; roles: int; enclosing: tuple[int, int, int, int] | None` (0-based lines and columns, already converted to character columns, see below).
  - `@dataclass SymbolInfo: symbol: str; kind: int; relationships: list[Relationship]; display_name: str`
  - `@dataclass Relationship: symbol: str; is_reference: bool; is_implementation: bool; is_type_definition: bool; is_definition: bool`
  - `@dataclass Document: path: str; language: str; position_encoding: int; occurrences: list[Occurrence]; symbols: list[SymbolInfo]`
  - `@dataclass ScipIndex: tool_name: str; tool_version: str; project_root: str; documents: list[Document]; external_symbols: list[SymbolInfo]`
  - `class ScipError(Exception)`
  - `def read_index(path: Path) -> ScipIndex` raises `ScipError` on truncated or malformed data.
  - `def read_index_bytes(data: bytes) -> ScipIndex`
  - `ROLE_DEFINITION = 0x1`
- Produces (in `scip_fixture.py`, test helper): `encode_index(tool="test", version="1", documents=[...]) -> bytes` plus `doc(path, occurrences, symbols=(), encoding=1)`, `occ(line, col, end_col, symbol, roles=0, enclosing=None, typed=True)`, `sym(symbol, kind=0, implements=())`. `typed=False` emits the deprecated int-list `range` (field 1) and `enclosing_range` (field 7); `typed=True` emits fields 8/9 and 10/11.

Field numbers (from scip.proto): Index {metadata 1, documents 2, external_symbols 3}; Metadata {tool_info 2, project_root 3}; ToolInfo {name 1, version 2}; Document {relative_path 1, occurrences 2, symbols 3, language 4, position_encoding 6}; Occurrence {range 1 (packed int32), symbol 2, symbol_roles 3, enclosing_range 7, single_line_range 8, multi_line_range 9, single_line_enclosing_range 10, multi_line_enclosing_range 11}; SingleLineRange {line 1, start_character 2, end_character 3}; MultiLineRange {start_line 1, start_character 2, end_line 3, end_character 4}; SymbolInformation {symbol 1, relationships 4, kind 5, display_name 6}; Relationship {symbol 1, is_reference 2, is_implementation 3, is_type_definition 4, is_definition 5}. PositionEncoding: 1 = UTF-8 byte offsets, 2 = UTF-16 units, 3 = UTF-32 (code points). Typed ranges take precedence over the deprecated ones.

- [ ] **Step 1: Write the failing tests** in `test_scip_reader.py`: `test_reads_typed_single_line_occurrence`, `test_reads_deprecated_range_and_enclosing_range` (typed=False gives the same `Occurrence` values), `test_multi_line_enclosing_range`, `test_reads_tool_info_documents_and_symbol_kind`, `test_truncated_bytes_raise_scip_error` (cut an encoded index in half), `test_random_bytes_raise_scip_error`, `test_unknown_fields_are_skipped` (append an unknown varint and length-delimited field to a document), `test_utf16_column_converted_to_character_column`: a document with `position_encoding=2` and file source `"é😀 foo()"` where the encoded start column is in UTF-16 units; the reader cannot see source, so it keeps the raw column and `convert_index` (Task 2) does the conversion. Here assert the reader preserves `position_encoding == 2` and the raw column unchanged.
- [ ] **Step 2: Run** `pytest src/tests/test_scip_reader.py -v`. Expected: FAIL, module not found.
- [ ] **Step 3: Implement** `reader.py` and `scip_fixture.py` per the interfaces. Approach: a small varint and length-delimited cursor, one parse function per message, unknown wire types skipped; any out-of-bounds read or bad wire type raises `ScipError`. Note: the encoder only has to produce what the tests need.
- [ ] **Step 4: Run** the same command. Expected: all PASS.
- [ ] **Step 5: Commit** `feat: read SCIP indexes without a protobuf dependency`.

### Task 2: Convert references to call edges

**Files:**
- Create: `src/aletheore/scip/convert.py`
- Test: `src/tests/test_scip_convert.py`

**Interfaces:**
- Consumes: Task 1 types; `aletheore.call_edges.model.CallEdge`.
- Produces:
  - `@dataclass ConvertResult: edges: set[CallEdge]; external: int; unresolved: int; call_sites: int; inheritance: list[tuple[str, str, str, str]]` (the inheritance tuples are `(file, symbol_qualified_name, kind, other_symbol)` where kind is `implements`; stored, not read by consumers in stage 1).
  - `def convert_index(index: ScipIndex, repo: Path, accepted: set[str] | None = None) -> ConvertResult` where `accepted` limits conversion to those document paths (Task 3 supplies it).
  - `CALLABLE_KINDS = {9, 17, 26, 80, 66, 68}` (Constructor, Function, Method, StaticMethod, AbstractMethod, ProtocolMethod).
  - `def qualified_name(symbol: str) -> str`: the descriptor path after the package part, e.g. `scip-typescript npm pkg 1.0 src/`a.ts`/Foo#bar().` gives `Foo.bar`.

Rules to implement (spec "Design" section):
1. Build `definitions`: symbol to (file, 1-based line of its Definition occurrence, qualified name), from occurrences with `roles & ROLE_DEFINITION`.
2. A symbol is callable if its `SymbolInfo.kind` is in `CALLABLE_KINDS`; if `kind` is 0 or missing, callable when the symbol string ends with `().` (method suffix).
3. For each non-definition occurrence of a callable symbol, caller = the definition occurrence in the same document with the smallest `enclosing` range containing the occurrence and whose symbol is callable; no enclosing callable means no edge and `unresolved += 1`. A reference to a callable symbol with no definition in the repo is `external += 1`. Otherwise add `CallEdge(caller_file, caller_qualified, line+1, callee_file, callee_qualified, "exact", callee_line, col)`. `call_sites` counts every non-definition reference to a callable symbol.
4. Columns: when `position_encoding` is 2 (UTF-16), convert the occurrence column to a character index by reading that line of the file from `repo`; if the file can't be read, keep the raw column.
5. Skip occurrences with `roles & 0x2` (Import).
6. Inheritance: for each `SymbolInfo` with a relationship where `is_implementation` is true, append a tuple to `inheritance`.

- [ ] **Step 1: Write failing tests** with `scip_fixture` indexes over tmp_path files: `test_reference_inside_function_becomes_exact_edge` (assert the full `CallEdge` including `confidence == "exact"`, 1-based `line`, `callee_line`), `test_import_occurrence_is_not_an_edge`, `test_non_callable_reference_is_not_an_edge` (kind Class), `test_kind_unset_method_uses_descriptor_suffix` (symbol ending `bar().`, kind 0, makes an edge), `test_reference_to_symbol_outside_repo_counts_external`, `test_reference_outside_any_callable_counts_unresolved`, `test_innermost_enclosing_definition_is_the_caller` (nested function), `test_utf16_column_converted_to_character_column` (source `é😀 foo()` written to disk: column of `foo` as UTF-16 units is 4, character index is 3; assert `CallEdge.col == 3`), `test_accepted_filter_limits_documents`, `test_implementation_relationship_recorded`, `test_qualified_name_from_symbol_string` (three symbol strings: TS method, Go function, Java method).
- [ ] **Step 2: Run** `pytest src/tests/test_scip_convert.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `convert.py`. Approach: two passes over documents (definitions first, references second); parse the symbol string's descriptors by hand (backtick-escaped names, suffixes `/` namespace, `#` type, `.` term, `().` method).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: turn SCIP references into exact call edges`.

### Task 3: Validate and merge

**Files:**
- Create: `src/aletheore/scip/validate.py`, `src/aletheore/scip/merge.py`
- Test: `src/tests/test_scip_merge.py`

**Interfaces:**
- Consumes: Task 1 and 2 types; `CallGraph`, `CallEdge`.
- Produces:
  - `@dataclass Rejection: path: str; reason: str`
  - `def validate_documents(index: ScipIndex, repo: Path, index_mtime: float) -> tuple[set[str], list[Rejection], bool]`: accepted paths, rejections (`"missing file"`, `"range outside file"`, `"unreadable"`), and `stale` true when any accepted file is newer than `index_mtime`.
  - `def merge_scip(graph: CallGraph, repo: Path, index_paths: list[Path]) -> dict`: mutates `graph` (drops tree-sitter edges whose `caller_file` is in an accepted document's path, adds that document's exact edges, adds converter `external` and `unresolved` counts to the graph's totals) and returns the evidence object `{"indexes": [{"tool": name, "version": v, "path": str(path.name), "files": n, "edges": n, "rejected": [{"path":..., "reason":...}], "stale": bool, "error": str|None}], "files_covered": int, "edges_by_source": {"scip": n, "tree-sitter": n}, "languages": [...]}`. An unreadable index adds an entry with `error` set and changes nothing. When two indexes cover the same file, the first one listed wins.

- [ ] **Step 1: Write failing tests**: `test_covered_file_uses_only_scip_edges`, `test_uncovered_file_keeps_tree_sitter_edges`, `test_missing_file_document_rejected_with_reason`, `test_range_beyond_file_length_rejected`, `test_stale_flag_when_source_newer_than_index` (use `os.utime`), `test_unreadable_index_changes_nothing_and_reports_error` (random bytes), `test_two_indexes_same_file_first_wins`, `test_edges_by_source_counts`, `test_no_indexes_returns_none_and_leaves_graph_unchanged`.
- [ ] **Step 2: Run** `pytest src/tests/test_scip_merge.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both modules. A document's path is repo-relative POSIX; reject paths that resolve outside `repo` (`..` or absolute) with reason `"path outside repository"`.
- [ ] **Step 4: Run** tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: merge SCIP edges per file with validation`.

### Task 4: The `exact` confidence value in storage and consumers

**Files:**
- Modify: `src/aletheore/call_edges/store.py` (`CALL_GRAPH_VERSION`, `_CONF`, `stored_edges`), `src/aletheore/change_impact.py:245-249,350-364` (`_CONFIDENCE_RANK`, `_weaker`), `src/aletheore/tests_for.py` (where it reads `stored_edges`), `src/aletheore/call_edges/query.py` (the `note` and rows), `src/aletheore/air_schema.py:238` (add `"scip": _ANY_OBJECT`)
- Test: `src/tests/test_scip_confidence.py`

**Interfaces:**
- Produces: `CALL_GRAPH_VERSION = 3`; stored confidence codes `0 = resolved, 1 = inferred, 2 = exact`; `stored_edges` decodes 2 to `"exact"` and still decodes version-2 sections; `_CONFIDENCE_RANK = {"exact": 0, "resolved": 1, "inferred": 2}` with `_weaker` unchanged in meaning (picks the lower-trust of two).

- [ ] **Step 1: Write failing tests**: `test_exact_edge_round_trips_through_store` (build a section with `map`-style rows by calling the encode path on a graph holding one exact edge, decode, compare), `test_version_2_section_still_decodes`, `test_change_impact_accepts_exact_edges` (a stored section with an exact edge between two functions: `change_impact` result lists the caller with confidence `"exact"` and no exception), `test_exact_ranks_above_resolved_in_ordering`, `test_weakest_edge_on_a_path_wins` (path of exact then inferred reports inferred), `test_tests_for_follows_exact_edge`, `test_air_schema_accepts_scip_key`.
- [ ] **Step 2: Run** `pytest src/tests/test_scip_confidence.py -v`. Expected: FAIL (`KeyError: 'exact'` in change_impact).
- [ ] **Step 3: Implement** the changes. Pull the encode step of `map_call_graph` into a helper `encode_graph(graph, present_languages) -> dict` in `store.py` so Task 5 and the tests share it. Check `code_graph_diff.py` and `evidence_*` for other `"resolved"`/`"inferred"` literals with `git grep -n '"inferred"' src/aletheore` and handle each.
- [ ] **Step 4: Run** the new test file plus `pytest src/tests/test_change_impact.py src/tests/test_change_impact_joins.py src/tests/test_tests_for*.py -v`. Expected: PASS, no regressions.
- [ ] **Step 5: Commit** `feat: store and rank exact call edges`.

### Task 5: Scan wiring, CLI flag and config

**Files:**
- Modify: `src/aletheore/call_edges/store.py` (`map_call_graph(repo_path, ignored_paths=None, scip_paths=None)`), `src/aletheore/evidence.py` (`scan_repository`: new `scip_paths: list[Path] | None = None`, passed at the `map_call_graph` call near line 827), `src/aletheore/cli.py` (`scan`: new option `--scip PATH`, repeatable; print one line per index: tool, files covered, edges, rejections), `src/aletheore/repo_config.py` (`DEFAULT_CONFIG["scip"] = {"index": []}`, validated like `ignored_paths`; relative paths resolve against the repo root)
- Test: `src/tests/test_scip_scan.py`

**Interfaces:**
- Consumes: `merge_scip(graph, repo, index_paths) -> dict | None` (Task 3), `encode_graph` (Task 4).
- Produces: `call_graph["scip"]` present only when at least one index path was given.

- [ ] **Step 1: Write failing tests** with a tmp repo plus a fixture index, calling `map_call_graph` directly and the CLI through typer's `CliRunner`: `test_map_call_graph_without_scip_has_no_scip_key_and_same_edges`, `test_map_call_graph_with_scip_marks_exact_edges`, `test_corrupt_index_scan_still_succeeds` (random bytes: edges equal the no-SCIP result, `scip.indexes[0].error` set), `test_cli_scip_flag_prints_coverage_line`, `test_config_scip_index_used_when_flag_absent`, `test_config_with_wrong_type_falls_back_to_default`, `test_watch_rebuild_unaffected` (`scan_repository(map_call_edges=False)` ignores scip paths).
- [ ] **Step 2: Run** `pytest src/tests/test_scip_scan.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the wiring. A missing index path given on the flag is a clear CLI error before scanning; a missing path from config is an `error` entry and a note, not a failure.
- [ ] **Step 4: Run** `pytest src/tests/test_scip_scan.py src/tests/test_cli.py -k "scan or scip" -v` (use whichever existing CLI test file covers `scan`). Expected: PASS.
- [ ] **Step 5: Commit** `feat: aletheore scan --scip imports exact edges`.

### Task 6: Measure on real indexes (stage 1 gate)

**Files:**
- Create: `docs/scip-measurement-2026-12-XX.md` (results; fill the date when run)
- No product code unless the measurement exposes a bug (fix it in the owning task's file with a test).

- [ ] **Step 1: Install indexers locally** (not in the repo): `scip-typescript` (`npm i -g @sourcegraph/scip-typescript`), `scip-go`, `scip-java` (coursier launcher), plus `rust-analyzer` (already at `/opt/homebrew/bin`). Record versions.
- [ ] **Step 2: Index at least 5 repos across 4 languages** that already have compiler-truth sets in `~/work/lsp-bridge/oracle/` (see `RESULTS.md` for which). Run each indexer in a scratch clone, never in the original.
- [ ] **Step 3: Check `kind`:** for each real index, count methods and functions whose `SymbolInfo.kind` is 0. If any indexer leaves methods unset, confirm Task 2's suffix fallback yields edges, and note the result.
- [ ] **Step 4: Score** with `edgescore.py <air.json> <truth.json>`: tree-sitter alone (`aletheore scan`) vs merged (`aletheore scan --scip index.scip`), per repo. Pass criteria from the spec: merged recall and precision never below tree-sitter alone on any repo; gain reported per language; import time for the largest repo recorded (set the "seconds not minutes" number from this).
- [ ] **Step 5: Write the results file** and show it to the user. Stop here: stage 2 starts only after they have read the numbers.

---

## Stage 2: local auto-run (starts only after Task 6 is reviewed)

### Task 7: Indexer runner

**Files:**
- Create: `src/aletheore/scip/run.py`
- Test: `src/tests/test_scip_run.py`

**Interfaces:**
- Produces:
  - `@dataclass IndexerSpec: language: str; binary: str; argv: list[str]; marker_files: tuple[str, ...]`
  - `INDEXERS: tuple[IndexerSpec, ...]`: `scip-typescript index --output {out}` (marker `tsconfig.json` or `package.json`), `scip-go --output {out}` (marker `go.mod`), `scip-java index --output {out}` (markers `pom.xml`, `build.gradle`, `build.gradle.kts`), `rust-analyzer scip . --output {out}` (marker `Cargo.toml`). Verify each flag against the installed version's `--help` during Task 6 and fix the table.
  - `def plan_runs(repo: Path, which=shutil.which) -> list[tuple[IndexerSpec, str]]`: indexers whose marker exists and binary is on PATH.
  - `def run_indexers(repo: Path, out_dir: Path, timeout: int = 600, runner=subprocess.run, which=shutil.which, say=print) -> tuple[list[Path], list[str]]`: for each planned run, `say("running <argv> in <repo>")`, run with `cwd=repo`, output into `out_dir` (a temp dir outside the repo), return produced `.scip` paths and notes for every skip, timeout or non-zero exit. Never raises.

- [ ] **Step 1: Write failing tests** with injected `runner` and `which`: `test_plans_only_languages_with_marker_and_binary`, `test_missing_binary_is_a_note_not_an_error`, `test_nonzero_exit_is_a_note_and_other_indexers_still_run`, `test_timeout_is_a_note`, `test_output_dir_is_outside_repo` (assert `out_dir` is not under `repo`), `test_announces_each_command_before_running`.
- [ ] **Step 2: Run** `pytest src/tests/test_scip_run.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `run.py`; use `aletheore.subprocess_utils` if it already provides a bounded-run helper (check its API first), else `subprocess.run` with `timeout`.
- [ ] **Step 4: Run** tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: detect and run SCIP indexers`.

### Task 8: `--scip-auto`

**Files:**
- Modify: `src/aletheore/cli.py` (`scan`: `--scip-auto/--no-scip-auto`, default off), `src/aletheore/repo_config.py` (`scip.auto`, bool), `src/aletheore/evidence.py` (call `run_indexers` into a `tempfile.TemporaryDirectory`, feed produced paths into `scip_paths`, append notes to `call_graph["scip"]["notes"]`)
- Test: `src/tests/test_scip_scan.py` (extend)

- [ ] **Step 1: Write failing tests** with a monkeypatched `run_indexers`: `test_scip_auto_off_by_default_runs_nothing`, `test_scip_auto_feeds_produced_index_into_merge`, `test_scip_auto_failure_note_does_not_fail_scan`, `test_scip_auto_never_set_by_hosted_worker_path` (the `github-app/scan_worker/jobs.py` call into `scan_repository` does not pass it; assert by grepping the module source in the test, so a later change is caught).
- [ ] **Step 2: Run** the new tests. Expected: FAIL.
- [ ] **Step 3: Implement.** Print the "running ..." lines (from `say`) through the existing CLI console so the user sees what is executed.
- [ ] **Step 4: Run** `pytest src/tests/test_scip_scan.py src/tests/test_scip_run.py -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: opt-in --scip-auto on the local CLI`.

### Task 9: Re-measure and document

- [ ] **Step 1: Repeat Task 6's scoring using `--scip-auto`** on the same repos; confirm the numbers match the manual-index run.
- [ ] **Step 2: Add a short "Exact edges with SCIP" section** to the CLI docs page that covers `scan` (find it with `git grep -n "check-vulnerabilities" docs README.md`), naming the flags, the supported indexers, the opt-in warning that auto-run executes the project's build tooling, and that tree-sitter still covers uncovered files.
- [ ] **Step 3: Commit** `docs: SCIP exact edges`.

---

## Self-review notes

- Spec coverage: reader, typed and deprecated ranges, position encodings (T1, T2), conversion rules and `kind` fallback (T2), per-file merge and validation (T3), `exact` and version 3 and consumer audit (T4), `--scip` and config and corrupt-input behavior (T5), oracle measurement and success criteria (T6), auto-run opt-in and never hosted (T7, T8), docs (T9). Inheritance data is stored not exposed, as the spec allows.
- Open from spec, handled as tasks: `kind` reliability is checked in T6 step 3; scip-python is deliberately absent from `INDEXERS` until its license is read, which is a separate decision for the user.
- Rebase risk: `feat/call-edge-gaps` also edits `call_edges/`; T4's `store.py` change is the likely conflict.

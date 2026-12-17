# Code Graph Index Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A persistent, uncapped code graph in `.aletheore/graph.db`, written by `aletheore scan`, with `explain`, `path` and `neighbors` commands that read only it.

**Architecture:** New package `src/aletheore/code_graph/` (rows, SQLite store behind a protocol, row builder, queries). The scan gets the uncapped call graph and writes the store beside `air.json`; `air.json` and every current consumer are untouched. The commands in `cli.py` are thin renderers over `queries.py`.

**Tech Stack:** Python, stdlib `sqlite3`, typer, pytest. Reuses `call_edges` (`build_call_graph`, `stored_edges`), `usage_edges`, `usages.parse_selector`, `tests_for._is_test_path`.

**Spec:** `docs/superpowers/specs/2026-12-14-code-graph-index-design.md`

## Global Constraints

- Worktree `~/dev/aletheore-wt-codegraph`, branch `feat/code-graph-index`. Do not change `air.json` content, any existing command's output, or `call_edges` extraction. `map_call_graph` must return exactly what it returns today.
- SQLite from the standard library; file `.aletheore/graph.db`; additive tables prefixed `code_`; the git-history tables are never touched. Repo-relative POSIX paths.
- Schema version row; a mismatch drops and rebuilds only the `code_` tables. Every write is one transaction; a reader never sees a partial graph; use `timeout=30` on connect.
- Kill switch: env `ALETHEORE_NO_CODE_GRAPH=1` skips the write. A failed write never fails the scan (log nothing user-visible beyond a one-line note in `--verbose`).
- Output never names Semgrep, Trivy, SCIP or other third-party tools. Confidence words are `resolved`, `inferred`, `exact`.
- Test env: venv in the session scratchpad, `pip install -e 'src[dev]'`, run pytest from `src/`. Scans in tests set `ALETHEORE_NO_EXACT_EDGES` (conftest already does).

## Review Focus

1. Two definitions that would get the same id (conditional `def f` twice in one file, overloads): ids stay unique and stable (`path::qualname`, then `path::qualname@line`).
2. A file deleted or renamed between scans: its symbols and outgoing edges go; edges from other files into it keep `dst_path`/`dst_name` with a null `dst_id`.
3. A scan killed mid-write: the previous graph is still fully readable.
4. Cycles in `path`/`neighbors`, no path, and an ambiguous name (lists the definitions, exits non-zero, never picks one).
5. A repo whose language has symbols but no edges: `explain` says so instead of reading as "nothing calls this".

---

### Task 0: Prerequisites

- [ ] **Step 1:** `git fetch origin` and confirm `origin/master` contains `src/aletheore/usage_edges.py` (PR #1658) and the `<module>` caller in `call_edges/python.py` (PR #1659). If either is missing, STOP and ask the user whether to wait or stack on the open branches.
- [ ] **Step 2:** Merge `origin/master` into the branch; run `pytest tests -k "usages or usage_edges or call_edge" -q`; expect PASS.

### Task 1: Rows and the SQLite store

**Files:**

- Create: `src/aletheore/code_graph/__init__.py`, `model.py`, `store.py`
- Test: `src/tests/test_code_graph_store.py`

**Interfaces:**

- Produces (`model.py`): frozen dataclasses `SymbolRow(id, path, name, qualname, kind, start_line, end_line, is_public)`, `EdgeRow(src_id, dst_id: str | None, dst_path, dst_name, kind, confidence, line, col)`; `CodeGraphRows(files: dict[str, tuple[str, str]], symbols: list[SymbolRow], edges: list[EdgeRow])` where `files[path] = (language, fingerprint)`; `GraphMeta(scanned_at, head_sha: str | None, evidence_version, call_graph_version: int)`; `ApplyResult(files_written, files_deleted, edges)`.
- Produces (`store.py`): `SCHEMA_VERSION = 1`; `class CodeGraphStore(Protocol)` with `apply(rows, meta) -> ApplyResult`, `meta() -> GraphMeta | None`, `symbols_named(name) -> list[SymbolRow]`, `symbol(id) -> SymbolRow | None`, `edges_from(ids: list[str], kinds=None) -> list[EdgeRow]`, `edges_to(ids, kinds=None) -> list[EdgeRow]`, `file_signals(path) -> dict | None` (churn and owners read from the existing `file_churn` table when present), `counts() -> dict`, `close()`; `class SQLiteCodeGraphStore(db_path)`; `default_code_graph_path(repo: Path) -> Path` (same file as `default_graph_db_path`).

- [ ] **Step 1: Write failing tests** `test_apply_then_read_round_trips`, `test_unchanged_file_is_not_rewritten` (second `apply` with identical rows returns `files_written == 0`), `test_changed_file_replaces_only_its_rows`, `test_deleted_file_removes_its_symbols_and_edges_but_keeps_inbound_edges_unresolved` (Review Focus 2), `test_schema_version_mismatch_rebuilds_only_code_tables` (git tables in the same file keep their rows), `test_interrupted_apply_leaves_previous_graph` (raise inside `apply` after the first insert via a monkeypatched `executemany`; Review Focus 3), `test_two_connections_apply_without_corruption`.
- [ ] **Step 2:** Run `pytest tests/test_code_graph_store.py -v`; expect FAIL (module missing).
- [ ] **Step 3:** Implement `model.py` and `SQLiteCodeGraphStore`. Tables `code_meta(key, value)`, `code_files(path PK, language, fingerprint)`, `code_symbols(id PK, path, name, qualname, kind, start_line, end_line, is_public)`, `code_edges(src_id, dst_id, dst_path, dst_name, kind, confidence, line, col)` with indexes on `src_id`, `dst_id`, `dst_name`, and `code_symbols(name)`. `apply` diffs fingerprints, replaces a changed file's symbols and outgoing edges, deletes vanished files' rows, then re-resolves inbound edges whose `dst_id` points at a deleted symbol to null; all in one `BEGIN IMMEDIATE` transaction.
- [ ] **Step 4:** Run the tests; expect PASS.
- [ ] **Step 5: Commit** `feat: code graph store in graph.db`.

### Task 2: Building rows from a scan

**Files:**

- Create: `src/aletheore/code_graph/build.py`
- Modify: `src/aletheore/usage_edges.py` (factor the per-edge match out of `resolved_callers` into `match_edge`, behaviour unchanged)
- Test: `src/tests/test_code_graph_build.py`

**Interfaces:**

- Consumes: `CallGraph`/`CallEdge` from `call_edges.model`; evidence `modules` (each has `path`, `language`, `symbols.functions/classes` with `name`, `start_line`, `end_line`, `is_public`).
- Produces (`usage_edges.py`): `match_edge(edge: dict, ranges_by_file: dict[str, list[tuple[int, int, str, str]]]) -> tuple[str, int] | None` returning `(path, start_line)` of the definition an edge targets (rule as in `resolved_callers`); `resolved_callers` calls it.
- Produces (`build.py`): `build_rows(modules: list[dict], graph: CallGraph) -> CodeGraphRows`.

- [ ] **Step 1: Write failing tests** in `test_code_graph_build.py`: `test_ids_are_path_qualname` (method inside a class range gets `m.py::A.get`), `test_duplicate_names_get_line_suffix` (Review Focus 1), `test_module_caller_gets_a_module_symbol` (`path::<module>`), `test_edge_maps_to_the_definition_not_a_same_line_neighbour` (same rule as usages), `test_constructor_edge_maps_to_the_class`, `test_unmappable_target_keeps_file_and_name_with_null_dst_id`, `test_go_receiver_method_qualname_comes_from_the_edge`, `test_fingerprint_changes_only_when_symbols_or_outgoing_edges_change`. Also keep `src/tests/test_usage_edges.py` and `test_usages_graph.py` unedited and green.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement `match_edge` (extract, no behaviour change) and `build_rows`: qualname from the enclosing class range, else (Go/Rust receivers) from the qualified callee name on edges into the symbol, else the bare name; `kind` is `function` or `class`; fingerprint = sha256 of the file's symbols plus its outgoing edges, sorted.
- [ ] **Step 4:** Run `pytest tests/test_code_graph_build.py tests/test_usage_edges.py tests/test_usages_graph.py tests/test_usages.py -q`; expect PASS.
- [ ] **Step 5: Commit** `feat: build code graph rows from a scan`.

### Task 3: Write the store during the scan

**Files:**

- Modify: `src/aletheore/call_edges/store.py` (add `build_call_section(repo_path, ignored_paths) -> tuple[dict, CallGraph | None]`; `map_call_graph` returns its first element, identical output), `src/aletheore/evidence.py` (near line 827)
- Create: `src/aletheore/code_graph/refresh.py`
- Test: `src/tests/test_code_graph_scan.py`

**Interfaces:**

- Produces: `refresh_code_graph(repo_path: Path, modules: list[dict], graph: CallGraph, scanned_at: str, evidence_version: str) -> ApplyResult | None` (None when disabled by `ALETHEORE_NO_CODE_GRAPH` or on any exception).

- [ ] **Step 1: Write failing tests**: `test_map_call_graph_output_is_unchanged` (golden dict on a two-file repo, compared with the pre-change function body saved in the test), `test_scan_writes_the_store` (scan a tmp repo, open the store, symbols and edges present, meta has the scan time), `test_scan_air_json_is_identical_with_and_without_the_store` (set the kill switch, scan twice, `air.json` equal after dropping timestamps; gate 1), `test_store_failure_does_not_fail_the_scan` (monkeypatch `apply` to raise), `test_rescan_unchanged_repo_writes_no_files`, `test_store_holds_more_edges_than_air_json_cap` (monkeypatch `MAX_STORED_EDGES` to 2 on a repo with 5 edges: `air.json` truncated, store complete; gate 2 in miniature).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement `build_call_section` by moving the body of `map_call_graph` and also returning the untruncated graph; call `refresh_code_graph` from `scan_repository` right after the call graph is mapped, using the same `modules`; skip when `map_call_edges` is false.
- [ ] **Step 4:** Run the new tests plus `pytest tests -k "call_edge or evidence or scan" -q`; expect PASS.
- [ ] **Step 5: Commit** `feat: scan writes the code graph index`.

### Task 4: Queries

**Files:**

- Create: `src/aletheore/code_graph/queries.py`
- Test: `src/tests/test_code_graph_queries.py`

**Interfaces:**

- Consumes: `CodeGraphStore` (Task 1), `usages.parse_selector`, `tests_for._is_test_path`.
- Produces: `class GraphQueryError(Exception)`; `resolve_selector(store, selector: str) -> list[SymbolRow]`; `explain(store, symbol: SymbolRow) -> dict` (keys `symbol`, `callers`/`callees` as counts by confidence plus the first 20 rows, `tests` (test files reaching it within 2 reverse hops), `signals` from `file_signals`, `note` when the language has symbols but no edges); `find_path(store, src: str, dst: str, *, any_direction: bool = False, max_hops: int = 12) -> dict` with `found`, `hops` (each `src`, `dst`, `kind`, `confidence`, `path`, `line`), `weakest`, `searched`; `neighbors(store, symbol_id: str, depth: int, direction: str) -> dict`; `freshness(store, evidence: dict | None) -> dict` (`stale: bool`, `reason`).

- [ ] **Step 1: Write failing tests** on a store built from rows by hand: `test_path_prefers_fewest_hops_then_stronger_confidence`, `test_path_follows_edge_direction_by_default_and_any_direction_on_request`, `test_path_with_a_cycle_terminates`, `test_no_path_reports_searched_count_not_an_error`, `test_weakest_hop_is_reported`, `test_ambiguous_selector_returns_all_definitions` and `test_unknown_selector_error_suggests_closest` (Review Focus 4), `test_explain_notes_a_language_with_no_edges` (Review Focus 5), `test_explain_lists_tests_reaching_the_symbol`, `test_neighbors_depth_and_direction_bounds`, `test_search_fetches_frontier_batches_not_the_whole_graph` (spy on `edges_from`: query count equals hop count).
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement. `find_path` is a breadth-first search expanding one frontier per store call; ties between equal-length paths broken by the larger minimum confidence rank (exact > resolved > inferred), then by symbol id for determinism.
- [ ] **Step 4:** Run; expect PASS.
- [ ] **Step 5: Commit** `feat: explain, path and neighbors over the code graph`.

### Task 5: CLI

**Files:**

- Modify: `src/aletheore/cli.py` (new commands `explain`, `path`, `neighbors` beside `usages`; add them wherever the command lists and help text name `usages`, found with `grep -n '"usages"' cli.py`)
- Test: `src/tests/test_code_graph_cli.py`

**Interfaces:** `aletheore explain SYMBOL [PATH] [--json]`, `aletheore path A B [PATH] [--any-direction] [--max-hops N] [--json]`, `aletheore neighbors SYMBOL [PATH] [--depth N] [--up|--down] [--json]`. Exit 0 on an answer (including "no path"), 1 on an error or an ambiguous name. A missing index prints `error: no code graph index; run 'aletheore scan' first` once. A stale index prints one `warning:` line to stderr and still answers.

- [ ] **Step 1: Write failing tests** with `CliRunner` over a scanned tmp repo: `test_explain_prints_definition_and_counts`, `test_path_prints_hops_and_weakest`, `test_ambiguous_name_exits_1_and_lists_definitions`, `test_missing_index_message_once`, `test_stale_index_warns`, `test_json_output_matches_queries_dict`, `test_commands_listed_in_help`.
- [ ] **Step 2:** Run; expect FAIL.
- [ ] **Step 3:** Implement as thin renderers; text layout as in the design's examples; `--json` prints the `queries.py` dict.
- [ ] **Step 4:** Run `pytest tests/test_code_graph_cli.py tests -k "help or usages or cli_json" -q`; expect PASS.
- [ ] **Step 5: Commit** `feat: explain, path and neighbors commands`.

### Task 6: Measurement and gates

**Files:**

- Create: `docs/code-graph-2026-12-14/gates.py`, `docs/code-graph-2026-12-14/RESULTS.md`

FastAPI and ERPNext checkouts and their `air.json` live in the benchmark scratchpad (`/private/tmp/claude-501/s/259557595586/scratchpad/h2h`, see the `usages-call-graph-and-module-caller-2026-12-14` memory); copy each repo to a fresh temp dir before scanning, because a scan writes `.aletheore/` into the repo.

- [ ] **Step 1: Gate 2** (`gates.py edges`): scan the copy, then compare edge count and a sha256 over sorted `(src_id, dst_path, dst_name, kind, confidence, line, col)` rows with the uncapped `build_call_graph` edges mapped the same way; symbols equal the scan's functions and classes. Expect equal on both repos.
- [ ] **Step 2: Gate 3** (`gates.py scan-time`): `aletheore scan` on the ERPNext copy five times with and five times without `ALETHEORE_NO_CODE_GRAPH`; report median wall time and the ratio; target at most 1.05.
- [ ] **Step 3: Gate 4** (`gates.py query-time`): `explain` and `path` on ERPNext, cold (first call) and warm (median of 20), against loading `air.json` and building the in-memory `CallGraphIndex`; target under 0.5 s.
- [ ] **Step 4: Gate 5**: pick 10 `path` pairs on FastAPI (seeded), print each hop's file:line, and check every hop by opening the line; record the check in `RESULTS.md`.
- [ ] **Step 5: Gate 1 and 6**: `air.json` identical with and without the store on both repos; kill a scan mid-write (SIGKILL after the first insert via a hook env) and read the previous graph. Record all outcomes, misses included, in `RESULTS.md`. If a gate fails, stop and report; do not merge.
- [ ] **Step 6: Commit** `docs: code graph index measurements`.

### Task 7: Final check

- [ ] **Step 1:** `pytest tests -k "code_graph or usages or usage_edges or call_edge or tests_for or change_impact or help or cli_json" -q`; expect PASS. Do not run the full suite unless asked.
- [ ] **Step 2:** `ruff check` on the new package and test files (from `src/`, using its config); pre-existing errors elsewhere stay.
- [ ] **Step 3:** Push and open a PR only if the user asks.

## Self-review notes

Spec coverage: store and tables (T1), identity and mapping (T2), scan write, kill switch, uncapped graph, gate 1 and 2 in miniature (T3), explain/path/neighbors, ambiguity, freshness (T4, T5), all six gates (T6), no consumer migration (none touched). Types: `CodeGraphRows`, `SymbolRow`, `EdgeRow` defined in T1 and used unchanged in T2 to T5; `match_edge` defined in T2 is the only change to existing code besides `build_call_section` and the scan hook.

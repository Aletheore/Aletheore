# Dashboard Architecture Map Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the card-stack local dashboard with an interactive architecture map (subsystems -> files -> functions -> source) that overlays scanned evidence and traces impact.

**Architecture:** New pure-Python modules turn `air.json` into a map model (grouping, layering, lenses, impact, node detail) exposed through new JSON routes in `dashboard.py`. A no-build vanilla JS + SVG front end in `static/` renders it; the old page stays at `/classic` until the map covers everything. The scanner is unchanged except the optional Phase D call-graph spike.

**Tech Stack:** Python 3 / Starlette (existing), pytest, vanilla JS + inline SVG (no bundler, no CDN).

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-architecture-map-design.md`. Visual reference: `docs/superpowers/mockups/dashboard-map/index.html` (+ `build_data.py`, which shows a working grouping/layering). The mockup is throwaway; port its look and interactions, not its code.

## Global Constraints

- No external scripts, fonts or network calls from the dashboard page (local-first). No JS build step.
- Read-only: the dashboard never writes to the repo or `.aletheore/`.
- Evidence paths are repo-relative POSIX strings; every file read by a route is confined to the repo root.
- Everything appears under the Aletheore name: no UI text, tooltip, badge, filter, search result or export names an underlying scanner (Bearer, Semgrep, Trivy, gosec, Bandit, Joern, PMD, SonarQube) or a vendor rule id. Never render a finding's `tool` field. Tests in Tasks 3 and 11 assert this.
- Anything inferred is labelled: function callers `"approximate"`, unresolved endpoints `"unresolved"`, missing owners `"unknown"`.
- First paint of `/` under 1s on this repo (376 files); top-level map capped at 20 cards (spec: 12-20).
- Work on a new branch `feat/dashboard-architecture-map` from `master` in a worktree (the current branch has unrelated uncommitted files). Commit prefix style: `feat:` / `test:` / `fix:`.
- Tests live in `src/tests/`; run from `src/` with the project's dev env: `python -m pytest tests/<file> -v`.

## Review Focus

1. Scan missing, or older/newer schema version: `/api/map` must answer the same 404/clear message as `/api/evidence`, never a 500.
2. Repo with no git (or no commits): changed/hotspot/ownership lenses degrade to "unavailable", map still renders.
3. `/api/source` path traversal (`../`, absolute paths, symlinks out of the repo), binary or non-UTF8 files, very long files (cap lines).
4. File content or names containing `<`, `&`, quotes: rendered escaped everywhere (cards, source pane, search results).
5. Degenerate graphs: one directory only, zero edges, cyclic subsystem imports, a function name defined in many files.

## File Structure

- Create `src/aletheore/map_model.py` - grouping, layering, lens scores, badges (`build_map`).
- Create `src/aletheore/map_detail.py` - `node_detail`, `read_source`, `impact` (file/subsystem exact, function approximate), `search`.
- Create `src/aletheore/map_changes.py` - changed-since-scan and scan-compare (Tasks 8, 18); PR overlay (Task 13).
- Modify `src/aletheore/dashboard.py` - routes only; keep logic out of it. Serve static files; move old page to `/classic`.
- Create `src/aletheore/static/map.html`, `map.css`, `map.js` (split `map.js` into `map-layout.js`, `map-panel.js`, `map-source.js` once past ~500 lines).
- Tests: `src/tests/test_map_model.py`, `test_map_detail.py`, `test_map_changes.py`, `test_dashboard_map_routes.py`.
- Confirm static files are included in the built package (check `pyproject.toml` package-data for `aletheore/static/*`) in Task 2.

---

## Phase A - Core map

### Task 1: Map model and `/api/map`

**Files:** Create `src/aletheore/map_model.py`; Modify `src/aletheore/dashboard.py` (route `/api/map`); Test `src/tests/test_map_model.py`, `src/tests/test_dashboard_map_routes.py`.

**Interfaces:**
- Produces: `build_map(evidence: dict, *, max_nodes: int = 20) -> dict` returning `{"nodes": [{"id","name","path","col","row","files","funcs","churn","secrets","dead","endpoints"}], "edges": [{"a","b","n"}], "totals": {...}, "scanned_at": str}`. Node ids are directory paths; an `"other"` node holds the merged remainder.

- [ ] **Step 1: Write failing tests** with a small hand-built evidence dict (3 dirs, known edges): `test_groups_files_by_directory_depth` (src/aletheore/X grouped at depth 3, others at depth 2), `test_merges_beyond_max_nodes_into_other` (max_nodes=2 -> 3 nodes incl. "other"), `test_edges_aggregate_counts_between_subsystems_and_skip_internal`, `test_layering_puts_importers_left_of_imported` (a imports b -> `col(a) < col(b)`), `test_cycle_does_not_raise_and_every_node_has_col_row`, `test_zero_edges_and_single_dir`, `test_badges_count_unaccepted_non_placeholder_secrets_only`.
- [ ] **Step 2: Run, verify FAIL** (`ImportError`).
- [ ] **Step 3: Implement `build_map`** in `map_model.py`. Layering: break cycles with a deterministic DFS (sorted order), then longest-path columns; rows sorted by file count desc then id. Port the logic proven in the mockup's `build_data.py`.
- [ ] **Step 4: Route test** in `test_dashboard_map_routes.py`: `test_api_map_returns_nodes` using the existing evidence fixture pattern from `test_dashboard.py`; `test_api_map_404_without_scan` (same message as `/api/evidence`). Add `api_map` to `dashboard.py` reusing `no_scan_response()` and `read_evidence`.
- [ ] **Step 5: Run both test files, PASS. Commit** `feat: map model and /api/map`.

### Task 2: Front-end shell, map render, collapsible panel

**Files:** Create `static/map.html`, `static/map.css`, `static/map.js`; Modify `dashboard.py` (serve `/` -> map page, `/classic` -> `DASHBOARD_HTML`, `/static/{name}` limited to the three map files + logos); Test `test_dashboard_map_routes.py`.

**Interfaces:** Consumes `/api/map` (Task 1). Produces global `window.MapApp` with `select(id)`, `setLens(name)`, `setPanel(html)` used by later tasks.

- [ ] **Step 1: Failing tests:** `test_index_serves_map_page` (`/` contains `id="stage"`), `test_classic_serves_old_dashboard` (`/classic` contains `Repo Overview`), `test_static_serves_only_whitelisted_files` (`/static/map.js` 200, `/static/../dashboard.py` and `/static/secrets.py` 404).
- [ ] **Step 2: Run, verify FAIL.**
- [ ] **Step 3: Build the page** from the mockup's look: header (repo, search box placeholder, lens segmented control, scanned-at), left rail (Map active; Findings, Endpoints, History, Security, Licenses, Git activity link to `/classic#...` until their own tasks), SVG edges + absolutely positioned cards, left-to-right layout from `col/row`, labelled edges (`N imports`, dashed for back-edges), side panel with the repo summary when nothing is selected. Side panel collapse: toggle tab + `]` key, state remembered in `localStorage`. Existing SSE `/events` triggers re-fetch of `/api/map` keeping selection.
- [ ] **Step 4: Verify in browser** (run `aletheore dashboard` on this repo): map renders, panel collapses, resize does not overlap the bottom bar. Check package-data includes `static/*`. Run route tests, PASS. Commit `feat: map page shell, /classic keeps old dashboard`.

### Task 3: Node detail, drill-down, evidence click-through

**Files:** Create `map_detail.py` (`node_detail`, `read_source`); Modify `dashboard.py` (`/api/node`, `/api/source`); extend `map.js`; Test `test_map_detail.py`, `test_dashboard_map_routes.py`.

**Interfaces:**
- Produces: `node_detail(evidence, node_id, *, map_model: dict) -> dict` -> `{"files": [{"path","churn","owner","funcs": [{"name","l0","l1","params"}],"findings": [{"kind","line","label"}]}], "findings": [...], "blast": {...}}`.
- Produces: `read_source(repo_path: Path, rel: str, *, max_lines: int = 2000) -> dict` -> `{"path","lines": [str], "truncated": bool}`; raises `SourceError` on any rejected path.
- Consumes: `build_map` node ids.

- [ ] **Step 1: Failing tests:** `test_node_detail_lists_files_ranked_by_churn`, `test_findings_pinned_to_function_by_line_range`, `test_read_source_rejects_parent_traversal`, `test_read_source_rejects_absolute_path`, `test_read_source_rejects_symlink_outside_repo`, `test_read_source_non_utf8_replaced_not_crashing`, `test_read_source_truncates_at_max_lines`.
- [ ] **Step 2: Run, FAIL.**
- [ ] **Step 3: Implement** both; `read_source` resolves and requires `resolved.is_relative_to(repo.resolve())` and that the path is a module in the scan. Routes: `/api/node?id=`, `/api/source?path=` (400 on `SourceError`).
- [ ] **Step 4: Front end:** double-click card -> files grid with breadcrumb and Esc to go back; file click -> function list; function click -> source pane highlighting `l0..l1` and scrolling to it; each badge and finding row opens the source at its line (evidence click-through). Escape all file text.
- [ ] **Step 5: Tests PASS; browser check; commit** `feat: drill-down to functions and source with pinned findings`.

### Task 4: Lenses

**Files:** Modify `map_model.py` (`lens_scores`), `dashboard.py` (`/api/map?lens=`), `map.js`; Test `test_map_model.py`.

**Interfaces:** Produces `lens_scores(map_model: dict, lens: str) -> dict[str, float]` (node id -> 0..1) for `risk | hot | dead | endpoints`. Unknown lens -> `ValueError`; route maps it to 400.

- [ ] **Step 1: Failing tests:** `test_risk_lens_weights_secrets_over_churn`, `test_all_zero_scores_when_no_signal`, `test_unknown_lens_raises`, `test_hot_lens_unavailable_without_git_returns_empty_with_reason`.
- [ ] **Step 2-5:** run FAIL; implement (formula from the mockup: risk = secrets*6 + churn/150 + dead*0.6, normalised); wire the segmented control to recolor card bars; run PASS; commit `feat: evidence lenses`.

### Task 5: Impact (blast radius)

**Files:** Modify `map_detail.py` (`impact`); `dashboard.py` (`/api/impact`); `map.js`; Test `test_map_detail.py`.

**Interfaces:** Produces `impact(evidence, repo_path, *, kind: str, target: str, direction: str) -> dict`: `kind` in `subsystem|file|function`, `direction` in `breaks|depends_on`. Result `{"nodes": [...], "exact": bool, "callers": [{"path","line","text"}]}`. Subsystem/file use the import graph (`dependents_of` for files) with `exact=True`; function uses `usages` hits with `exact=False` and lists ambiguous definitions separately.

- [ ] **Step 1: Failing tests:** `test_subsystem_breaks_follows_importers_transitively`, `test_depends_on_direction`, `test_file_impact_matches_dependents_of`, `test_function_impact_is_marked_approximate`, `test_function_defined_in_two_files_returns_both_definitions_not_merged`, `test_unknown_target_is_a_clear_error`.
- [ ] **Step 2-5:** FAIL; implement reusing `dependents.dependents_of` and `usages._symbol_definitions` / git-grep helpers via a small public wrapper in `usages.py` (`usage_hits(evidence, repo_path, symbol)`); UI: bottom bar toggle, red highlight, count, side panel list with "approximate" tag; PASS; commit `feat: impact tracing`.

### Task 6: Large-repo readability

**Files:** Modify `map_model.py`, `map.js`, `map.css`; Test `test_map_model.py`.

- [ ] **Step 1: Failing tests** on three generated evidence fixtures (30, 400, 3000 files): `test_node_count_never_exceeds_cap`, `test_build_map_under_one_second_for_3000_files`, `test_edge_count_pruned_to_top_n_by_weight` (keep strongest 60 plus all edges touching a selected node, applied client-side by flag in response `"pruned": true`).
- [ ] **Step 2-5:** FAIL; implement pruning flag; UI: fade unselected edges, edge labels only on hover/selection, zoom + pan with wheel/drag, "fit" button; browser-check on this repo and on a large repo scan; PASS; commit `feat: readable large maps`.

## Phase B - Rest of v1

### Task 7: Uncertainty labels

**Files:** Modify `map_detail.py`, `map_model.py`, `map.js`; Test `test_map_detail.py`.
- [ ] **Step 1: Failing tests:** `test_unresolved_endpoint_flagged`, `test_unknown_owner_label`, `test_function_callers_carry_approximate_flag` (assert `"confidence": "approximate"` on every function-level hit, `"exact"` on import-level).
- [ ] **Step 2-5:** FAIL; add a `confidence` field to impact/callers/endpoints/ownership payloads; UI shows a small "approximate" / "unresolved" / "unknown" tag with a hover explanation; PASS; commit `feat: label inferred data`.

### Task 8: "Changed since last scan" lens

**Files:** Create `src/aletheore/map_changes.py` (`changed_since_scan`); Modify `/api/map?lens=changed`; Test `test_map_changes.py`.

**Interfaces:** `changed_since_scan(repo_path: Path, evidence: dict, previous: dict | None) -> {"files": {path: "added|modified|deleted"}, "functions": {path: [names]}}`; compares the latest two `history/` snapshots using `history._compute_curated_diff` / `code_graph_diff.diff_modules` where they fit, else working-tree `git status`. Falls back to `{"unavailable": reason}` with no history and no git.

- [ ] **Step 1: Failing tests:** `test_added_modified_deleted_between_two_snapshots`, `test_changed_functions_detected_by_name_and_range`, `test_no_previous_snapshot_returns_unavailable`, `test_no_git_and_no_history_returns_unavailable`.
- [ ] **Step 2-5:** FAIL; implement; UI: new "Changed" lens, changed badge on cards, changed files/functions listed in the panel; PASS; commit `feat: changed-since-last-scan lens`.

### Task 9: Real subsystem names

**Files:** Modify `map_model.py` (`name_subsystems`); Test `test_map_model.py`.
- [ ] **Step 1: Failing tests:** `test_other_bucket_is_split_by_next_level_directory_when_large`, `test_monorepo_workspaces_become_top_level_nodes`, `test_duplicate_leaf_names_disambiguated_with_parent` (two `utils` dirs -> `app/utils`, `site/utils`), `test_names_are_deterministic_across_runs`.
- [ ] **Step 2-5:** FAIL; implement (use `repository.monorepo.workspaces` when detected; otherwise directory depth rules from Task 1, re-splitting any bucket over 25% of files); PASS; commit `feat: better subsystem naming`. Optional LLM naming stays out of scope.

### Task 10: Shareable views and standalone export

**Files:** Modify `map.js` (URL hash state); Create `map_export.py` (`export_html(repo_path: Path, out: Path) -> Path`); Modify `cli.py` (`aletheore dashboard --export out.html`); Test `test_map_export.py`.

**Interfaces:** Hash format `#n=<node>&f=<file>&fn=<name>&lens=<lens>&dir=<breaks|depends_on>`; export inlines `map.html/css/js` and a JSON snapshot of `/api/map`, node details and capped source, readable offline with no server.

- [ ] **Step 1: Failing tests:** `test_export_is_single_file_without_external_urls` (no `http://`/`https://` script or link tags), `test_export_contains_map_nodes`, `test_export_embeds_no_files_outside_scan`, plus a JS-free parser test `test_hash_roundtrip` implemented in Python against the documented format string.
- [ ] **Step 2-5:** FAIL; implement; UI: state <-> hash sync so copied URLs reopen the same view; CLI flag; PASS; commit `feat: shareable links and HTML export`.

## Phase C - Follow-ups

### Task 11: Findings and endpoints pages linked to the map

**Files:** Modify `map.js` / `map.html`; add `/api/findings` and `/api/endpoints` in `dashboard.py` (reuse `build_evidence_summary` blocks); Test `test_dashboard_map_routes.py`.
- [ ] **Step 1: Failing tests:** `test_api_findings_lists_secrets_vulns_licenses_with_node_ids`, `test_api_endpoints_includes_file_line_handler_and_node_id`.
- [ ] **Step 2-5:** FAIL; implement; UI: rail items open list pages; clicking a row selects its node and opens source at the line; PASS; commit `feat: findings and endpoints pages`. Then point the remaining rail items (History, Git activity, Licenses) at in-page views or remove them; retire `/classic` only when every card there has a home (separate commit).

### Task 12: Search that jumps

**Files:** Modify `map_detail.py` (`search`); `dashboard.py` (`/api/search?q=`); `map.js`; Test `test_map_detail.py`.

**Interfaces:** `search(evidence, map_model: dict, q: str, *, limit: int = 20) -> list[{"kind": "subsystem|file|function|endpoint","label","path","line","node"}]`, ranked exact > prefix > substring; empty/whitespace query -> `[]`.

- [ ] **Step 1: Failing tests:** `test_exact_function_name_ranks_first`, `test_endpoint_found_by_path_fragment`, `test_empty_query_returns_empty`, `test_results_capped_at_limit`, `test_special_characters_do_not_break_matching`.
- [ ] **Step 2-5:** FAIL; implement; UI: dropdown, arrow keys, Enter zooms to the card then opens source; `/` focuses the box; PASS; commit `feat: search`.

### Task 13: PR / branch overlay

**Files:** Modify `map_changes.py` (`overlay_for_diff`); `dashboard.py` (`/api/overlay?base=&head=`); `map.js`; Test `test_map_changes.py`.

**Interfaces:** `overlay_for_diff(repo_path: Path, evidence: dict, base: str, head: str) -> {"files": {path: status}, "functions": {path: [names]}, "nodes": [ids], "blast": [ids]}`; refs validated against `git rev-parse --verify` and passed as argv, never through a shell; function ranges come from hunk headers intersected with `symbols` line ranges.

- [ ] **Step 1: Failing tests** against a temp git repo fixture: `test_changed_functions_from_hunk_ranges`, `test_blast_is_union_of_importers_of_changed_files`, `test_invalid_ref_returns_clear_error`, `test_ref_with_shell_metacharacters_rejected`, `test_no_git_returns_unavailable`.
- [ ] **Step 2-5:** FAIL; implement; UI: branch/PR picker (local branches from `git.branches` evidence plus a free-text ref), changed nodes pulse, blast radius shaded, changed functions listed; PASS; commit `feat: PR overlay`.

### Task 14: Layout stability

**Files:** Modify `map_model.py`, `map.js`; Test `test_map_model.py`.
- [ ] **Step 1: Failing tests:** `test_layout_identical_for_identical_evidence`, `test_small_change_moves_few_nodes` (add one file; at most 2 nodes change col/row), `test_node_order_independent_of_input_order` (shuffle modules).
- [ ] **Step 2-5:** FAIL; implement tie-breaks (sort by id, then file count) and keep previous `col/row` when the graph shape is unchanged (store last layout in `.aletheore/map-layout.json`, written only by the scan or an explicit `--save-layout`, so the dashboard stays read-only); PASS; commit `feat: stable layout`.

## Phase D - Later (each needs its own go/no-go)

### Task 15: Call-graph spike (Python only)

**Files:** Create `src/aletheore/scanner/py_calls.py`; Test `src/tests/test_py_calls.py`. Spike only: decide with measurements before extending.
- [ ] **Step 1: Failing tests:** `test_resolves_direct_call_to_imported_function`, `test_method_call_on_self_resolved_within_class`, `test_unresolvable_call_listed_as_unresolved_not_dropped`.
- [ ] **Step 2-5:** FAIL; implement `resolve_calls(module: dict, modules: dict[str, dict]) -> list[{"caller","callee","line"}]` using `ast` plus the existing import graph; measure resolved fraction on this repo and report it; PASS; commit `feat: python call-edge spike`. Stop here and ask the owner before wiring into `impact()` or touching other languages (memory: Kotlin/Swift gaps are type-inference).

### Task 16: Compare two scans

**Files:** Modify `map_changes.py` (`compare_maps`); `dashboard.py` (`/api/map?compare=<snapshot>`); `map.js`; Test `test_map_changes.py`.

**Interfaces:** `compare_maps(old: dict, new: dict) -> {"added_nodes","removed_nodes","added_edges","removed_edges","grown": {id: delta_files}}`.

- [ ] **Step 1: Failing tests:** `test_added_and_removed_nodes`, `test_edge_weight_changes_reported`, `test_incompatible_snapshot_skipped_with_reason`, `test_compare_with_self_is_empty`.
- [ ] **Step 2-5:** FAIL; implement using `history.list_snapshots` and the schema-guarded loader; UI: snapshot dropdown, green/red edges and cards; PASS; commit `feat: compare scans`.

---

## Self-review notes

- Spec coverage: map, drill, impact, lenses, badges, search, SSE refresh (Tasks 1-6, 12); non-goals untouched; function layer exact/approximate split (Tasks 3, 5, 7); constraints (no CDN, read-only, path-confined) are in Global Constraints and Task 3 tests. User asks: collapsible panel (Task 2); all eleven suggested items map to Tasks 8 (changed), 3 (evidence), 7 (uncertainty), 9 (names), 10 (share/export), 13 (PR overlay), 11 (findings/endpoints), 12 (search), 14 (stability), 15 (call graph), 16 (compare); large-repo risk is Task 6.
- Names used across tasks: `build_map`, `node_detail`, `read_source`, `impact`, `search`, `changed_since_scan`, `overlay_for_diff`, `compare_maps`, `lens_scores`, `export_html`, `MapApp`.
- Open for the executor: exact CSS/visual polish (should read as Aletheore), edge routing details, pruning threshold (60 is a starting value to tune in Task 6).

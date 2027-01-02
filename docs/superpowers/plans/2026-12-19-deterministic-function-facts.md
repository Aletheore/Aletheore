# Deterministic Function Facts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Aletheore's scan evidence rich enough, with no LLM at index time, that a small local model answers behavior, data, route and cross-repo questions about a repository as well as it does when given Repowise's LLM-written context.

**Architecture:** A new `function_facts` package extracts, per function and per language, the facts a developer needs to answer "what does this do": ordered calls (resolved through the existing call-edge extractors), guards and the action each guard takes, returns, raises, status codes, fields read and written, decorators and annotations. Cross-file passes add constant folding, data-model facts, test-derived facts and route/client cards. A deterministic retrieval and pack builder renders these into compact cards with explicit "not shown" markers, and a deterministic claim guard checks an answer's citations and named symbols against the index. An answer-quality benchmark lives in the repo and gates every stage.

**Tech Stack:** Python 3.12, tree-sitter (the 12 grammars already used by `aletheore.call_edges`), existing `code_graph` store, pytest. No new runtime dependencies.

**Spec:** the "Measured gap" section directly below. The benchmark rig that produced it was scratch work and is rebuilt in-repo by Tasks 1 and 2.

## Measured gap (what this plan is closing)

64 source-checked questions over four RealWorld apps (FastAPI, Spring, Express, React) in six kinds, judged blind by sub-agents. Coverage is the share of gold facts answered correctly (a partial counts half). The small model is `nvidia/nemotron-3.5-lightning-30b-a3b` (about 3B active parameters), the large one `gpt-6-luna`.

| Pack given to the model | Behavior | Data | Cross-repo | Route | Impact | Navigation | Overall | Answers with a false claim |
|---|---|---|---|---|---|---|---|---|
| 30B + scan evidence | 0.10 | 0.13 | 0.11 | 0.26 | 0.59 | 0.52 | 0.31 | 19% |
| 30B + evidence + prototype digest | 0.31 | 0.35 | 0.24 | 0.35 | 0.61 | 0.53 | 0.41 | 23% |
| 30B + evidence + raw source | 0.54 | 0.45 | 0.23 | 0.34 | 0.60 | 0.50 | 0.45 | 9% |
| Repowise + Luna (semantic search on) | 0.66 | 0.38 | 0.08 | 0.36 | 0.49 | 0.48 | 0.42 | 5% |

Findings that shape the tasks: behavior and data are the big gaps; the prototype digest (calls, returns and raises with line numbers, tree-sitter only, four languages) recovered about 40% of the behavior gap; false claims rose with the digest because it listed calls without the conditions that connect them; cross-repo is weak for every system. Limits of the evidence: one run, 64 questions, a model judge, a 30B proxy for a 4B model, and only Python, Java and TypeScript/JavaScript covered.

## Global Constraints

- No LLM call at scan or index time. A model may be used only to answer a question, and by the benchmark.
- Never show third-party engine names (Bearer, Semgrep, Trivy and similar) in any UI, CLI output or doc; all findings appear as Aletheore.
- Cover all 12 extractor languages: Python, TypeScript/JavaScript, Java, Kotlin, Go, Rust, C#, PHP, Ruby, Swift, C, C++. A language is "done" only when its question set meets the gate in Task 14.
- New facts live in the code-graph index, not in `air.json`, so `schemas/air.schema.json` and `docs/AIR-SCHEMA.md` do not change unless a task says so.
- The MCP profile size test (`test_mcp_server.py`, budget currently 27,600) must keep passing; extend an existing tool before adding one.
- Public repo rules: branch from `origin/master`, never edit master directly, a non-author reviews the PR, and the user merges. Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. The PR body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
- Paid API calls (the large-model benchmark arms) need the user's go-ahead with a cost estimate first. Judging uses sub-agents, never a paid judge.
- Dev runs use a sandbox `HOME`. The system `python3.12` has a click mismatch that breaks the CLI, so run tests and the CLI from a venv with the repo installed editable.
- The user is fixing route-scanner gaps separately (duplicate FastAPI routes, anonymous Express handlers, literal-over-param matching, query strings, `symbol` null on client calls). Tasks 10 and 11 consume those fixes and add tests for any that are still open; they do not re-implement them.

## Review Focus

- A function whose file has parse errors (tree-sitter ERROR nodes): facts for the intact functions are still emitted, and the file is flagged `partial`, never silently complete.
- Generated, minified or vendored code (very long lines, `node_modules`, `vendor`, `target`, `.min.js`): excluded or capped, never dominating a pack.
- Dynamic dispatch, reflection and metaprogramming (`getattr`, `send`, `Class.forName`, macros, decorators with computed arguments): the fact is marked `unresolved`, never guessed.
- Very large or deeply nested functions, lambdas and anonymous handlers: output is capped with an explicit truncation marker, and anonymous handlers get a stable name derived from their route or enclosing call.
- Mixed-language repos, Windows line endings and non-UTF-8 files: extraction and line numbers stay correct per file, and one failing language never blocks the others.

---

## File structure

Create (all under `src/aletheore/function_facts/` unless noted):
- `model.py`: dataclasses for facts. `spec.py`: `LanguageSpec` and the registry. `engine.py`: shared extraction walk. `langs/<language>.py`: one spec per language (12 files).
- `resolve.py`: attach resolved callees from `call_edges`. `constants.py`: cross-file constant folding. `datamodel.py`: types, fields, constraints, response shapes. `assertions.py`: test-derived facts.
- `route_cards.py`: join route, handler, middleware, facts. `service_cards.py`: client call to route to handler chains.
- `retrieve.py`: question-kind classifier and ranking. `render.py`: cards and packs under a budget. `claim_guard.py`: deterministic answer check. `store.py`: persistence in the code-graph index.
- `benchmarks/answer-quality/` (repo root): runner, pack builder, question sets, scoring script, judging instructions, README.
- Tests: `src/tests/test_function_facts_*.py`, one file per module, with fixture sources under `src/tests/fixtures/function_facts/<language>/`.

Modify: `src/aletheore/cli.py` (new `facts` command), `src/aletheore/mcp_server.py` (extend an existing tool), `src/aletheore/code_graph/store.py` (new table), `src/aletheore/tool_router.py` (route question kinds), `CHANGELOG.md`, `docs/` (one reference page).

---

### Task 1: In-repo answer-quality benchmark harness

**Files:**
- Create: `benchmarks/answer-quality/build_packs.py`, `run_arm.py`, `score.py`, `JUDGING.md`, `README.md`, `questions/realworld-fastapi.json`, `realworld-spring.json`, `realworld-express-react.json`
- Test: `src/tests/test_answer_quality_bench.py`

**Interfaces:**
- Produces: `build_packs.build(question_id: str, question: str, arm: str) -> str` (arms `floor|evidence|source|digest|facts`); `score.summarize(judged_dir: Path, mapping: Path) -> dict` returning coverage, wrong-claims, usefulness per system and per kind; question JSON items `{id, kind, difficulty, question, gold_facts: [{fact, evidence}], files_needed}`.

- [ ] **Step 1: Write the failing test** `test_question_pointers_resolve`: every `evidence` pointer in the three question files resolves to an existing file and an in-range line in the corpus checkout named in the README (skipped with a clear message when the corpus is absent). Add `test_score_unblinds_and_aggregates` with a two-question judged fixture asserting coverage 0.5 for one yes plus one no, and a "partial" counting 0.5.
- [ ] **Step 2: Run** `cd src && python -m pytest tests/test_answer_quality_bench.py -q` and confirm it fails (module missing).
- [ ] **Step 3: Port** the scratch rig (`build_packs.py`, `run_arm.py`, `score.py`) into `benchmarks/answer-quality/`, parameterised by `--corpus` and `--model`; keys are read from environment variables only. Copy the 64 questions with the unverified gold facts (spring-18, spring-20, exr-04, exr-20, exr-11/14, fastapi-15/16) relabelled `"verified": false` and excluded from scoring by default.
- [ ] **Step 4: Run the test**; expect PASS. Run `python benchmarks/answer-quality/build_packs.py evidence` against a local scan and confirm 64 packs build.
- [ ] **Step 5: Commit** `feat: answer-quality benchmark harness`.

### Task 2: Question sets for the other nine languages

**Files:**
- Create: `benchmarks/answer-quality/questions/realworld-<language>.json` for Kotlin, Go, Rust, C#, PHP, Ruby, Swift, C, C++ (use the RealWorld-style implementations already in `~/dev/endpoint-realworld-corpus`; for C and C++ use the largest HTTP-serving or CLI repo in the corpus and say so in the README).
- Modify: `benchmarks/answer-quality/README.md` (corpus table: repo, commit, language).

**Interfaces:**
- Produces: for each language at least 20 questions across the six kinds (behavior, data, route, impact, navigation, cross), same JSON shape as Task 1, each gold fact with a `path:line` pointer.

- [ ] **Step 1: Write the failing test** `test_every_language_has_a_question_set`: the 12 languages each have a file with at least 20 questions and at least three kinds represented; extend `test_question_pointers_resolve` to the new files.
- [ ] **Step 2: Run it** and confirm it fails.
- [ ] **Step 3: Author the sets** with independent sub-agents (one per language) that may read only source, never scan output. Validate every pointer with the Task 1 checker, then spot-check ten random facts per language by hand. Mark inferred facts `"verified": false`.
- [ ] **Step 4: Run the test**; expect PASS.
- [ ] **Step 5: Baseline** each new language with the evidence arm only (small model, free key) and record the numbers in the README as that language's starting point. Commit `feat: answer-quality question sets for 12 languages`.

### Task 3: Facts model, store and the `aletheore facts` command

**Files:**
- Create: `src/aletheore/function_facts/__init__.py`, `model.py`, `store.py`
- Modify: `src/aletheore/code_graph/store.py`, `src/aletheore/cli.py`
- Test: `src/tests/test_function_facts_store.py`

**Interfaces:**
- Produces in `model.py`: frozen dataclasses `Call(line: int, callee_text: str, args_text: str, resolved_file: str|None, resolved_name: str|None, confidence: str)`, `Guard(line: int, condition: str, action: str, action_line: int)`, `Ret(line: int, text: str, status: str|None)`, `Raise(line: int, exc_type: str, message: str|None, status: str|None)`, `FieldAccess(line: int, target: str, mode: str)` (mode `read|write`), `FunctionFacts(file: str, qualified_name: str, start_line: int, end_line: int, signature: str, decorators: tuple[str,...], docstring: str|None, calls: tuple[Call,...], guards: tuple[Guard,...], returns: tuple[Ret,...], raises: tuple[Raise,...], fields: tuple[FieldAccess,...], flags: tuple[str,...])`, `FileFacts(file: str, language: str, functions: tuple[FunctionFacts,...], partial: bool)`. Flags are drawn from `{"truncated","partial_parse","unresolved_calls","dynamic"}`.
- Produces in `store.py`: `save(repo: Path, files: list[FileFacts]) -> None`, `load(repo: Path, file: str|None = None) -> list[FileFacts]`.

- [ ] **Step 1: Write failing tests**: `test_roundtrip_preserves_every_field`, `test_load_single_file_filters`, `test_store_is_additive_to_existing_index` (an index built before this change still opens and `load` returns `[]`).
- [ ] **Step 2: Run** and confirm failure.
- [ ] **Step 3: Implement** the dataclasses and a `function_facts` table in the code-graph index DB (read `code_graph/store.py` first and reuse its connection and migration style); implement `facts <path-or-symbol> [--json]` in `cli.py` reading via `store.load`, printing "not indexed yet, run aletheore scan" when empty.
- [ ] **Step 4: Run tests** plus `python -m pytest tests/test_cli.py -q`; expect PASS.
- [ ] **Step 5: Commit** `feat: function facts model, store and facts command`.

### Task 4: Shared extraction engine with Python and TypeScript/JavaScript

**Files:**
- Create: `src/aletheore/function_facts/spec.py`, `engine.py`, `langs/__init__.py`, `langs/python.py`, `langs/typescript.py`
- Test: `src/tests/test_function_facts_engine.py`; fixtures `src/tests/fixtures/function_facts/python/`, `.../typescript/`

**Interfaces:**
- Produces in `spec.py`: `LanguageSpec(name: str, suffixes: tuple[str,...], function_nodes: frozenset[str], call_nodes: frozenset[str], return_nodes: frozenset[str], raise_nodes: frozenset[str], branch_nodes: frozenset[str], assign_nodes: frozenset[str], decorators: Callable[[Node, bytes], tuple[str,...]], function_name: Callable[[Node, bytes], str], status_literals: re.Pattern)`; `spec_for(path: str) -> LanguageSpec | None`.
- Produces in `engine.py`: `extract_file(path: str, source: bytes, spec: LanguageSpec) -> FileFacts`.
- Consumes: Task 3 model.

- [ ] **Step 1: Write failing tests** with fixtures: `test_python_calls_in_source_order_with_lines`; `test_python_decorator_args_kept` (`@router.get("/user", status_code=200)`); `test_python_raise_http_exception_carries_status_code` (`status_code=403` yields `Raise.status == "403"`); `test_ts_inline_express_handler_named_from_route` (name `router.post('/users')`); `test_ts_res_status_json_is_a_return_with_status` (`res.status(201).json(...)` gives `Ret.status == "201"`); `test_parse_error_file_is_partial_but_keeps_intact_functions`; `test_nested_functions_get_their_own_entries`.
- [ ] **Step 2: Run** and confirm failure.
- [ ] **Step 3: Implement** the engine as one recursive walk driven by `LanguageSpec` tables (the prototype in the scratch rig, `digest.py`, is a starting point, not the design), with a per-function cap (calls 40, guards 20, returns/raises 10) that sets the `truncated` flag.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: function facts engine for Python and TypeScript/JavaScript`.

### Task 5: Guards, status codes and response facts (all engine languages so far)

**Files:**
- Modify: `engine.py`, `langs/python.py`, `langs/typescript.py`
- Test: `src/tests/test_function_facts_guards.py`

**Interfaces:**
- Consumes: Task 4 engine. Produces populated `FunctionFacts.guards` and `Ret.status`/`Raise.status`.

- [ ] **Step 1: Write failing tests**: `test_if_guard_with_early_return_is_a_guard` (`if not user: raise HTTPException(404)` gives `Guard.condition == "not user"` and `action == "raise HTTPException(status_code=404)"`); `test_guard_chain_keeps_order`; `test_try_except_maps_caught_type_to_action`; `test_ts_early_return_guard`; `test_condition_text_is_capped_with_marker` (a 400-character condition is capped at 160 and marked).
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** guard extraction as: a branch whose consequent is a return/raise/continue or response call becomes a `Guard`; catch clauses become guards with the caught type as condition. Named status constants stay as written here (folding is Task 8).
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: guard and status facts`.

### Task 6: JVM-family languages (Java, Kotlin, C#)

**Files:**
- Create: `langs/java.py`, `langs/kotlin.py`, `langs/csharp.py`
- Test: `src/tests/test_function_facts_jvm.py`; fixtures per language

**Interfaces:** each module exposes `SPEC: LanguageSpec` registered in `spec.py`.

- [ ] **Step 1: Write failing tests** per language: Java `test_java_annotations_with_arguments` (`@PutMapping`, `@Valid @RequestBody`, `@PreAuthorize("hasRole('X')")`), `test_java_response_entity_status`, `test_java_throws_clause_and_throw_statement`; Kotlin `test_kotlin_elvis_throw_is_a_guard`, `test_kotlin_require_check_are_guards`, `test_kotlin_when_branches_are_guards`; C# `test_csharp_attributes_authorize_and_route`, `test_csharp_ok_notfound_returns_carry_status` (`Ok(...)` is 200, `NotFound()` is 404, `StatusCode(409)`), `test_csharp_throw_new`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** the three specs. Library status helpers (`ResponseEntity.ok`, `Ok()`, `NotFound()`) map to codes through a small shared table in `spec.py`, listed in the docs page so users can see it.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: function facts for Java, Kotlin and C#`.

### Task 7: Systems and scripting languages (Go, Rust, C, C++, PHP, Ruby, Swift)

**Files:**
- Create: `langs/go.py`, `rust.py`, `c.py`, `cpp.py`, `php.py`, `ruby.py`, `swift.py`
- Test: `src/tests/test_function_facts_other_langs.py`; fixtures per language

**Interfaces:** each module exposes `SPEC: LanguageSpec`.

- [ ] **Step 1: Write failing tests** (language idioms that must become facts): Go `test_go_err_check_is_a_guard` (`if err != nil { return ... }`), `test_go_http_error_and_json_status` (`http.Error(w, msg, 400)`, `c.JSON(200, x)`); Rust `test_rust_question_mark_is_a_propagation_guard`, `test_rust_match_arms_with_err_returns`, `test_rust_http_response_status`; C and C++ `test_c_negative_return_and_exit_are_guards`, `test_cpp_throw_and_catch`; PHP `test_php_abort_and_json_status` (`abort(404)`, `response()->json($x, 201)`), `test_php_request_validate_rules_listed`; Ruby `test_ruby_render_json_status`, `test_ruby_before_action_and_rescue_from_recorded`; Swift `test_swift_guard_else_is_a_guard`, `test_swift_try_and_throws`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** the seven specs. Where an idiom cannot be expressed as node tables (Rails callbacks, Laravel route files), add a hook function in that language module and list it in the module docstring.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: function facts for Go, Rust, C, C++, PHP, Ruby and Swift`.

### Task 8: Resolved callees and the constant folder

**Files:**
- Create: `resolve.py`, `constants.py`
- Test: `src/tests/test_function_facts_resolve.py`, `test_function_facts_constants.py`

**Interfaces:**
- Produces: `attach_callees(files: list[FileFacts], graph: CallGraph) -> list[FileFacts]` filling `Call.resolved_file/resolved_name/confidence` from `aletheore.call_edges` edges matched by caller, line and column, and setting `unresolved_calls` when a call site has no edge and is not provably external; `ConstantTable` plus `build_constant_table(repo: Path, files: list[FileFacts]) -> ConstantTable` and `fold(expr: str, file: str, table: ConstantTable) -> str | None`.

- [ ] **Step 1: Write failing tests**: `test_edge_matches_call_by_line_and_column`; `test_unmatched_internal_call_sets_unresolved_flag`; `test_external_call_is_not_flagged`; `test_fold_named_http_status` (`HttpStatus.CREATED` becomes `201`, `status.HTTP_404_NOT_FOUND` becomes `404`); `test_fold_settings_default_prefix` (`settings.api_prefix` becomes `/api` when a default exists); `test_fold_cross_file_constant`; `test_fold_returns_none_for_runtime_values`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** constants as: module-level literals, enum members, class constants, config-default fields and framework status enums, resolved across imports with a depth limit of 4.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: callee resolution and constant folding for function facts`.

### Task 9: Data-model facts and response shapes

**Files:**
- Create: `datamodel.py`
- Test: `src/tests/test_function_facts_datamodel.py`

**Interfaces:**
- Produces: `TypeFacts(file: str, name: str, kind: str, start_line: int, fields: tuple[FieldFacts,...], bases: tuple[str,...], relations: tuple[str,...])`; `FieldFacts(name: str, type_text: str, constraints: tuple[str,...], default: str|None, line: int)`; `extract_types(path: str, source: bytes, spec: LanguageSpec) -> list[TypeFacts]`; `response_keys(fn: FunctionFacts, source: bytes) -> tuple[str,...]` (keys of returned dict/object/map literals).

- [ ] **Step 1: Write failing tests**: `test_pydantic_model_fields_with_constraints`; `test_jpa_entity_fields_and_relations` (`@ManyToOne`, `@Column(nullable=false)`); `test_ts_interface_and_class_fields`; `test_go_struct_tags_kept` (`json:"x" validate:"required"`); `test_rust_struct_derive_serde`; `test_orm_migration_table_columns` (reuse `orm_migrations.py` and `schema_map.py`, do not duplicate); `test_response_keys_from_dict_literal`; `test_enum_members_listed`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** per-language field extraction through `LanguageSpec` hooks and join with the existing schema and migration extractors; store as an extra table next to `function_facts`.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: data-model facts`.

### Task 10: Test-derived behavior facts

**Files:**
- Create: `assertions.py`
- Modify: `src/aletheore/tests_for.py` only if its test-to-source mapping needs exposing
- Test: `src/tests/test_function_facts_assertions.py`

**Interfaces:**
- Produces: `TestFact(test_file: str, test_name: str, line: int, target_file: str|None, target_name: str|None, route: str|None, expectation: str)`; `extract_test_facts(repo: Path, files: list[FileFacts]) -> list[TestFact]`.
- Consumes: Task 8 resolution, existing `tests_for`.

- [ ] **Step 1: Write failing tests**: `test_pytest_status_assertion_links_route` (`client.get("/api/x")` with `assert r.status_code == 403` gives route `/api/x`, expectation `status 403`); `test_junit_mockmvc_expect_status`; `test_jest_supertest_expect`; `test_go_table_test_names_become_expectations`; `test_test_name_alone_is_kept_as_expectation`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** by reading test function names, string literals and the status or equality assertions inside them, linked to targets through resolved calls or literal route strings.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: test-derived behavior facts`.

### Task 11: Route cards and service cards

**Files:**
- Create: `route_cards.py`, `service_cards.py`
- Test: `src/tests/test_function_facts_route_cards.py`, `test_function_facts_service_cards.py`

**Interfaces:**
- Produces: `RouteCard(method: str, path: str, handler_file: str, handler_name: str, handler_lines: tuple[int,int], middleware: tuple[str,...], auth: tuple[str,...], request_type: str|None, response_keys: tuple[str,...], status_codes: tuple[str,...], expectations: tuple[str,...], facts: FunctionFacts|None)`; `build_route_cards(endpoints: list[dict], facts: dict[str, FileFacts], constants: ConstantTable, tests: list[TestFact]) -> list[RouteCard]`; `ServiceCard(client_file: str, client_line: int, method: str, path: str, route: RouteCard|None, ambiguous: bool)`; `build_service_cards(http_clients: dict, cards: list[RouteCard]) -> list[ServiceCard]`.
- Consumes: `api_endpoints` and `http_clients` from the scan, Tasks 3 to 10.

- [ ] **Step 1: Write failing tests** against the RealWorld fixtures: `test_fastapi_route_has_one_card_with_full_path` (fails today while duplicates exist; mark `xfail` only if the user's fix has not landed, with the reason in the test); `test_express_inline_handler_joined_to_facts`; `test_spring_card_has_auth_and_validation_from_annotations`; `test_literal_route_beats_param_route_in_client_match` (`/articles/feed` must not also match `/articles/:slug`); `test_query_string_stripped_for_matching_and_kept_for_display`; `test_service_card_for_frontend_call_names_backend_handler`; `test_unmatched_client_call_has_route_none_not_a_guess`.
- [ ] **Step 2: Run**, confirm which tests fail and why; record the open route-scanner gaps in the PR description.
- [ ] **Step 3: Implement** the joins by handler file and line range, middleware from route registration order, and auth from decorators, annotations and guard facts; for any gap still open after the user's fixes, fix it at its source in `endpoints.py` or `http_client_calls.py` with a test in `test_endpoints.py`.
- [ ] **Step 4: Run tests** including `test_endpoints.py`; expect PASS.
- [ ] **Step 5: Commit** `feat: route and service cards`.

### Task 12: Retrieval, question-kind routing and pack rendering

**Files:**
- Create: `retrieve.py`, `render.py`
- Modify: `src/aletheore/tool_router.py`
- Test: `src/tests/test_function_facts_retrieve.py`, `test_function_facts_render.py`

**Interfaces:**
- Produces: `classify_question(question: str) -> str` returning one of `route|behavior|data|impact|navigation|cross`; `rank(question: str, repo: Path, k: int = 8) -> list[Candidate]` (lexical match over identifiers, docstrings, route paths and facts text, plus call-graph and import proximity, no embeddings); `render_function(f: FunctionFacts, budget_chars: int) -> str`; `render_pack(question: str, repo: Path, budget_tokens: int = 5000) -> str`.

- [ ] **Step 1: Write failing tests**: `test_classify_covers_each_kind` (a table of 24 sample questions, four per kind, at least 90% correct); `test_rank_puts_route_handler_first_for_route_question`; `test_render_states_what_is_not_shown` (a function with `unresolved_calls` renders a line saying so; a truncated one renders `…(N more calls not shown)`); `test_render_is_deterministic` (same input, byte-identical output); `test_pack_respects_budget`; `test_render_uses_no_third_party_engine_names`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** with per-kind pack templates (a route question leads with the route card, a behavior question with the function card and callee one-liners, a data question with type facts and response keys, an impact question with callers). Rendering is template text: for example "PUT /user -> CurrentUserApi.updateProfile (api/CurrentUserApi.java:40-49); validates request body (@Valid UpdateUserParam); calls userService.updateUser(...) at L46; returns 200 {user}".
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: deterministic retrieval and pack rendering`.

### Task 13: Deterministic claim guard

**Files:**
- Create: `claim_guard.py`
- Modify: `src/aletheore/citation_verifier.py` only to expose helpers it already has
- Test: `src/tests/test_function_facts_claim_guard.py`

**Interfaces:**
- Produces: `Violation(kind: str, text: str, detail: str)` with kind `missing_file|bad_line|unknown_symbol|unsupported_status`; `check_answer(answer: str, repo: Path) -> list[Violation]`.

- [ ] **Step 1: Write failing tests**: `test_cited_file_that_does_not_exist_is_flagged`; `test_cited_line_past_end_of_file_is_flagged`; `test_named_function_absent_from_index_is_flagged`; `test_status_code_claim_not_present_in_function_facts_is_flagged` (an answer says 404 for a handler whose facts hold only 401 and 200); `test_clean_answer_has_no_violations`; `test_not_shown_statements_are_never_flagged`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** by extracting `path:line` citations, backticked identifiers and status numbers from the answer and checking each against the index and facts; reuse `citation_verifier`.
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat: deterministic claim guard`.

### Task 14: Wire into scan, expose, document

**Files:**
- Modify: `src/aletheore/scanner/graph.py` or the scan driver that calls `call_edges` (add the facts pass after call edges, in parallel with the existing parse), `src/aletheore/mcp_server.py`, `src/aletheore/cli.py`, `CHANGELOG.md`
- Create: `docs/function-facts.md`
- Test: `src/tests/test_function_facts_scan.py`, `test_mcp_server.py` (size budget)

**Interfaces:**
- Produces: facts built on every scan, incremental per file (unchanged files reuse stored facts); the existing MCP `query`/`evidence` surface returns `facts` and `pack` when asked (decide by measuring against the size budget, extend an existing tool if the budget allows, otherwise add one field only).

- [ ] **Step 1: Write failing tests**: `test_scan_populates_function_facts_for_every_language_fixture`; `test_second_scan_reuses_unchanged_file_facts` (assert fewer parses); `test_one_language_failure_does_not_block_others`; `test_scan_time_overhead_under_15_percent` on the Camel-sized fixture or a scaled-down stand-in; `test_mcp_profile_size_within_budget`.
- [ ] **Step 2: Run**, confirm failure.
- [ ] **Step 3: Implement** the wiring, the field or tool exposure, the docs page (what is extracted per language, the status-helper table, limits and the "not shown" meaning), and the CHANGELOG entry.
- [ ] **Step 4: Run** the new tests plus `tests/test_mcp_server.py`, `tests/test_cli.py`, `tests/test_scanner_correctness.py`; expect PASS.
- [ ] **Step 5: Commit** `feat: build and expose function facts on scan`.

### Task 15: Gate run, per language, against Repowise

**Files:**
- Modify: `benchmarks/answer-quality/README.md` (results table), `docs/function-facts.md` (honest limits)

**Interfaces:**
- Consumes: Tasks 1, 2 and 12 benchmark arms `evidence` and `facts`.

- [ ] **Step 1: Get approval** for the paid arms with a cost estimate from the Task 1 token counts. Until then run only the free small-model arms.
- [ ] **Step 2: Run** the small model on arms `evidence` and `facts` for all 12 language sets, then Luna on `facts` and Repowise (indexed per language with its own tooling) on the same questions; judge with sub-agents using `JUDGING.md`, blind and shuffled.
- [ ] **Step 3: Check the gate.** Per language, the small model on `facts` must (a) beat its own `evidence` arm by at least 0.15 overall coverage, (b) reach at least 0.55 on behavior and 0.50 on data questions, and (c) have no more than 10% of answers with a false claim; across the three original apps it must also match or beat Repowise's overall coverage (0.42). These targets are goals set from the measured gap, not predictions; record each miss with its cause.
- [ ] **Step 4: Write up** results and the residual gap (questions that need intent, cross-function narrative or runtime values) in the README.
- [ ] **Step 5: Commit** `docs: function facts gate results`, then open the PR for non-author review.

---

## What stays outside this plan on purpose

A purpose sentence per function ("what is this for") and cross-function narrative need a model or a human. The plan measures how much of the gap closes without one; the Task 15 write-up decides whether an optional, cached, claim-checked summary layer is worth adding later.

## Self-review notes

- Spec coverage: behavior and data gaps (Tasks 4 to 9), routes and cross-repo (11), false claims (5, 12, 13), all 12 languages (2, 4, 6, 7, 15), measurement (1, 2, 15), non-LLM requirement (global constraints, Task 12 retrieval without embeddings).
- Type names are consistent across tasks (`FunctionFacts`, `FileFacts`, `LanguageSpec`, `RouteCard`, `ServiceCard`, `ConstantTable`, `TestFact`, `Violation`).
- Proportion: the plan is long because it covers 12 languages and five cross-file passes; each task holds interfaces and tests, not implementations.
- Open decisions, to settle when the task starts: the exact code-graph table layout (Task 3), whether MCP exposure fits as a field or needs one tool (Task 14), and which repo stands in for C and C++ (Task 2).

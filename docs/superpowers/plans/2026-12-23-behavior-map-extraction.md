# Behavior Map, Part 1: Matrices and Extraction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove what the scan misses with tests in all 13 languages, then make function facts record every construct in gap group A.

**Architecture:** `function_facts` stays the only syntax-tree walker. New record types sit beside the existing ones on `FunctionFacts`, filled by the shared walk in `engine.py` from per-language tables in `LanguageSpec`. A marker matrix, with strict expected failures, tracks each gap until it closes.

**Tech Stack:** Python 3.11+, tree-sitter, pytest, SQLite.

**Spec:** `docs/superpowers/specs/2026-12-23-behavior-map-and-diff-design.md`

## Why this is part 1 of 4

The spec holds four separate deliverables. Each gets its own plan, written when the one before it lands, because stage 0 may still change the gap register.

| Plan | Spec stages | Covers |
| --- | --- | --- |
| 1 (this one) | 0 and 1 | Both matrices, labelled repositories, all of A |
| 2 | 2 | B, C, D: named effects, starting points, mapper holes |
| 3 | 3 | E: configuration, infrastructure, schema, contracts |
| 4 | 4 | F: behavior diff in the comment, CLI, JSON and MCP |

## Global Constraints

- Languages: Python, JavaScript, TypeScript, Java, Kotlin, C#, Go, Rust, PHP, Ruby, Swift, C, C++. No new languages. Every task covers all 13, or records "does not exist in this language" with a reason.
- PR 1955 must be merged first. Branch from `origin/master`.
- No model calls and no running of the scanned program.
- No third-party scanner name in any output.
- Credential redaction runs before anything is stored or hashed.
- Existing cards do not change: new facts are not rendered in this plan. The only intended changes are cards for files with one constant (Task 4), Ruby and expression-body returns (Task 6) and the Go label fix (Task 7).
- Scan time: at most 10% on top of a scan with function facts.
- Every new dataclass field has a default, so rows stored by an older version still load.
- Bump `EXTRACTOR_VERSION` in `engine.py` in every task that changes what is recorded.
- Run tests with `HOME` set to a temporary folder. From `src`: `HOME=$(mktemp -d) python -m pytest tests/<file> -q`.
- Commit messages and pull request descriptions end with the repository's usual attribution lines.
- One pull request per task. Each adds a line to `CHANGELOG.md` and updates `docs/function-facts.md`.

## Review Focus

1. A credential assigned or passed as an option (`client.api_key = "..."`) must never reach the database, in text or as a hash. Test in Task 3.
2. A 5,000-line function or generated file must stay bounded and say it was cut. Test in Task 8.
3. A file with a syntax error must still give facts for the rest, marked `partial_parse`. Test in Task 8.
4. An index written before the upgrade must load without an error and be rebuilt by the next scan. Test in Task 3.
5. A script whose code is all top-level must not flood question answering with one giant function. Test in Task 4.

## Files

| File | Responsibility |
| --- | --- |
| `src/aletheore/function_facts/model.py` | New records and their loading |
| `src/aletheore/function_facts/engine.py` | The walk; calls the collectors below |
| `src/aletheore/function_facts/settings.py` (new) | Assignments and literal options to `Setting` |
| `src/aletheore/function_facts/conditions.py` (new) | Conditions, normal form, call context |
| `src/aletheore/function_facts/errors.py` (new) | `ErrorFact` |
| `src/aletheore/function_facts/embedded.py` (new) | Code inside components, templates and notebooks |
| `src/aletheore/function_facts/spec.py`, `langs/*.py` | Per-language tables for the above |
| `src/tests/behavior/` (new) | Both matrices, their fixtures and the labelled set |

---

### Task 1: Construct matrix

**Files:**

- Create: `src/tests/behavior/__init__.py`, `src/tests/behavior/constructs.py`, `src/tests/test_behavior_constructs.py`
- Create: `src/tests/behavior/constructs/a.{py,js,ts,kt,cs,go,rs,php,rb,swift,c,cpp}` and `A.java`, copied from `docs/superpowers/plans/2026-12-23-behavior-map-probe/`, which is then deleted

**Interfaces:**

- Produces: `MARKERS: dict[str, str]` (marker to the record that must hold it), `ABSENT: dict[tuple[str, str], str]` (language, marker to reason), `KNOWN_GAPS: set[tuple[str, str]]`, `holds(facts: FileFacts, record: str, text: str) -> bool`

- [ ] **Step 1: Copy the fixtures and add five markers to every file where the construct exists**

  `M_NESTED`: a call inside two nested `if`s. `M_EMPTYCATCH`: the exception type of a handler with an empty body. `M_RETERR`: the message of an error that is returned (Go, Rust, C). `M_EXPR`: a string returned by an expression body (Kotlin, Swift, C#, JS and TS arrows, Rust, Ruby). `M_ASYNC`: an argument of an awaited or spawned call (already in the Go file).

- [ ] **Step 2: Write the matrix**

  `MARKERS` maps to the record that must hold the marker, so a marker that merely appears in a neighbour's text does not count:

  | Record | Markers |
  | --- | --- |
  | `calls` | TOP, CATCH, BLOCK, LOOP, LAMBDA, NESTED, ASYNC |
  | `settings` | ASSIGN, LOCAL, OBJ |
  | `conditions` | COND, TERN, WHILE |
  | `accesses` | INDEX, DEL |
  | `errors` | EMPTYCATCH, RETERR |
  | `returns` | RET, EXPR |
  | `types` | CONFIG, FIELD, CLASSDEC |
  | `signature_or_decorators` | PARAM |

  A fixture that deletes or reads through a call (`cache.remove("M_DEL")`, `idx("M_INDEX")`) goes in `ABSENT` for that cell with the reason "written as a call", and must be found in `calls`. `holds` returns `False` for a record type that does not exist yet.

```python
@pytest.mark.parametrize("language,marker", CELLS)
def test_construct_is_recorded(language, marker, request):
    if (language, marker) in KNOWN_GAPS:
        request.applymarker(pytest.mark.xfail(strict=True, reason="gap register"))
    assert holds(facts_for(language), MARKERS[marker], f"M_{marker}")

def test_every_cell_is_accounted_for():
    for language in LANGUAGES:
        for marker in MARKERS:
            assert (f"M_{marker}" in source(language)) != ((language, marker) in ABSENT)
```

- [ ] **Step 3: Run it with `KNOWN_GAPS = set()`, and put exactly the failing cells into `KNOWN_GAPS`**

  Run: `python -m pytest tests/test_behavior_constructs.py -q`. Expected afterwards: no failures, only passes and xfails. `strict=True` makes a later task fail until it removes the cell it closed.

- [ ] **Step 4: Update rows A6, A9 and A16 in the spec's gap register with what was found, then commit**

  `git commit -m "test: construct matrix for function facts in 13 languages"`

### Task 2: Effect matrix and labelled repositories

**Files:**

- Create: `src/tests/behavior/effects/<language>/<library>.<ext>`, `src/tests/behavior/effects.json`, `src/tests/test_behavior_effects.py`
- Create: `src/tests/behavior/labelled/repos.json`, `src/tests/behavior/labelled/<repo>.json`, `src/scripts/score_behavior_map.py`

**Interfaces:**

- Produces: effect rows `{"file", "line", "kind", "operation", "target", "expect": "found" | "absent"}`; kinds are the 19 names used by plan 2: `db`, `transaction`, `cache`, `http`, `rpc`, `event`, `file`, `process`, `service`, `access_check`, `input_rule`, `response`, `error`, `crypto`, `telemetry`, `flag`, `concurrency`, `exit`, `shared_state`
- Produces: `score_behavior_map.py --facts <json> --labels <dir>` printing correct, reported, labelled and found per language

- [ ] **Step 1: Write fixtures**

  For each language and kind, use the one or two most common libraries, including every library named in D1 to D3. Each file holds one real use and one lookalike (`cache.get` on a plain dictionary, `client.post` on a class defined in the file). Where the language has no such ecosystem, add a row to `effects.json` under `absent_kinds` with the reason.

- [ ] **Step 2: Test the fixtures themselves**

```python
def test_every_language_and_kind_is_covered():
    assert missing_pairs(LANGUAGES, KINDS, rows, absent_kinds) == []

def test_each_kind_has_a_lookalike():
    assert [p for p in covered_pairs(rows) if not has_absent_row(p)] == []

def test_fixture_parses(path):
    assert facts_for(path).partial is False
```

  `test_effect_is_found` is parametrized over the rows and skipped with "plan 2" until `aletheore.behavior.effects` can be imported.

- [ ] **Step 3: Settle the "check" rows D1, D2 and D5 by running today's HTTP and event mappers over these fixtures; record the result in the spec**

- [ ] **Step 4: Choose and label the repositories**

  Two per language, permissively licensed, not used in any earlier Aletheore benchmark, one web service and one library or tool where possible. `repos.json` pins `url` and `commit`. For each, take 20 functions with `random.Random(20261223).sample` over functions of 5 lines or more, read the source, and write every effect as a row. No scanner output may be looked at while labelling, and no paid model is used. The set is not opened again while rules are written.

- [ ] **Step 5: Test the scorer on a three-row example (2 correct of 3 reported, 2 of 4 labelled found) and commit**

  `git commit -m "test: effect matrix, labelled repositories and scorer"`

### Task 3: Records, storage and settings (A2, A3, A12)

**Files:**

- Create: `src/aletheore/function_facts/settings.py`, `src/tests/test_function_facts_settings.py`
- Modify: `model.py`, `engine.py`, `redact.py`, `spec.py`, `langs/*.py`

**Interfaces:**

- Produces in `model.py`:

```python
@dataclass(frozen=True)
class Setting:
    line: int
    target: str        # "client", "httpx.get", "Opts", or "" for a local
    key: str           # "timeout"; dotted for nested options: "retry.max"
    value: str
    form: str          # "assign" | "option" | "local"
    sha: str = ""      # set only when `value` was cut
```

- `FunctionFacts.settings: tuple[Setting, ...] = ()`; `sha: str = ""` added to `Call`, `Guard` and `Ret`
- `text_and_sha(node, src, cap) -> tuple[str, str]` in `engine.py`: the capped text, and the first 16 hex characters of SHA-256 over the full whitespace-collapsed, **redacted** text when it was cut, else `""`
- `collect_settings(node, spec, src) -> list[Setting]` in `settings.py`
- `LanguageSpec` gains `setting_nodes`, `literal_nodes`, `pair_nodes` (all `frozenset[str]`)

- [ ] **Step 1: Write the failing tests**, parametrized over all 13 languages with that language's spelling

```python
def test_three_spellings_give_the_same_key_and_value(language, assign, option):
    assert key_values(assign) == key_values(option) == {("timeout", "30")}

def test_a_change_past_the_cut_changes_the_hash():
    a, b = call_in(f'f("{"x" * 300}a")'), call_in(f'f("{"x" * 300}b")')
    assert a.args_text == b.args_text and a.sha != b.sha

def test_a_credential_is_neither_stored_nor_hashed():
    one, two = (repr(facts(f'client.api_key = "{v}"')) for v in ("sk-live-aaaa1111", "sk-live-bbbb2222"))
    assert "sk-live" not in one and one == two

def test_an_index_from_before_the_upgrade_loads(tmp_path):
    save_rows_without_new_fields(tmp_path)
    assert store.load(tmp_path)[0].functions[0].settings == ()
```

- [ ] **Step 2: Run them; expected: FAIL (`Setting` is not defined)**

- [ ] **Step 3: Implement**

  A nested literal gives dotted keys to depth 3. An option passed directly to a call takes the callee as `target`; one bound to a name takes the constructor name, or `""`. `redact.py` sends each setting's value through `redact_value(key, value)`, as it does for `FieldFacts.default`. Cap: 160 settings per function, counted in `omitted` like the others.

- [ ] **Step 4: Remove the ASSIGN, LOCAL and OBJ cells from `KNOWN_GAPS`; bump `EXTRACTOR_VERSION`**

- [ ] **Step 5: Run `python -m pytest tests/test_function_facts_*.py tests/test_behavior_constructs.py -q`; expected: PASS, no unexpected passes. Commit**

  `git commit -m "feat(function-facts): record settings and flag cut text"`

### Task 4: Top-level code, class annotations, lone constants (A1, A7, A8)

**Files:** modify `engine.py`, `datamodel.py`, `constants.py`, `retrieve.py`, `langs/{typescript,csharp,php,swift}.py`; test `src/tests/test_function_facts_module.py`

**Interfaces:**

- Produces: `MODULE = "<module>"` in `model.py`, the qualified name of a file's top-level code, matching the caller name the call graph uses. Emitted only when the file has a top-level call, setting or condition. Not emitted for C.

- [ ] **Step 1: Write the failing tests**

```python
def test_top_level_calls_belong_to_the_module(language):
    assert "schedule" in callees(function(facts_for(language), "<module>"))

def test_module_calls_are_linked_through_the_call_graph():
    assert module_call("job()").resolved_name == "job"

def test_functions_are_not_repeated_inside_the_module():
    assert "inner_only" not in callees(function(facts("def f():\n    inner_only()\nf()\n"), "<module>"))

def test_module_code_is_not_offered_as_an_answer():
    assert all(c.function.qualified_name != "<module>" for c in candidates("what does the script do", big_script))
```

- [ ] **Step 2: Run; expected: FAIL (no `<module>` function)**

- [ ] **Step 3: Implement**

  In `extract_file`, start the stack with a root `_Collector` in place of `None`, and let a class body fall back to it only for static initialisers. Java static blocks, C# top-level statements and Go or C++ initialised globals all attach there. Ruby's `<class body>` is unchanged. `retrieve.py` drops `<module>` from its candidates. Class annotations go into the existing `TypeFacts.annotations`. The default of `attach_constant_cards(min_constants=...)` becomes 1.

- [ ] **Step 4: Remove the TOP, CLASSDEC and CONFIG cells; bump the version; run the same two test sets as Task 3; commit**

  `git commit -m "feat(function-facts): top-level code, class annotations and lone constants"`

### Task 5: Every condition, keyed reads and deletes (A4, A5, A6)

**Files:** create `src/aletheore/function_facts/conditions.py`, `src/tests/test_function_facts_conditions.py`; modify `model.py`, `engine.py`, `spec.py`, `langs/*.py`

**Interfaces:**

- Produces:

```python
@dataclass(frozen=True)
class Condition:
    line: int
    text: str
    normal: str        # formatting-proof form, compared by the diff
    form: str          # "if" | "ternary" | "loop" | "case"
    exits: bool        # True when a Guard was recorded for the same branch
    sha: str = ""
```

- `FunctionFacts.conditions: tuple[Condition, ...] = ()`
- `FunctionFacts.accesses: tuple[FieldAccess, ...] = ()` with `mode` `"key_read"` or `"delete"`. This is separate from `fields`, so existing cards and ranking are unchanged.
- `normal_form(node: Node, src: bytes) -> str`
- `LanguageSpec` gains `ternary_nodes`, `loop_nodes`, `index_nodes`, `delete_nodes`

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("a,b", [("err!=nil", "err != nil"), ("(x)", "x"), ("'a' == b", '"a" == b'), ("f(a, b,)", "f(a, b)")])
def test_formatting_does_not_change_the_normal_form(a, b): assert normal(a) == normal(b)

@pytest.mark.parametrize("a,b", [("x > 1", "x >= 1"), ("a and b", "a or b"), ("not x", "x"), ('"a b"', '"ab"'), ("a - b", "b - a")])
def test_a_different_condition_stays_different(a, b): assert normal(a) != normal(b)

def test_exit_flag_matches_the_guards(language):
    assert {c.line for c in fn.conditions if c.exits} == {g.line for g in fn.guards if g.condition.startswith(BRANCH)}
```

- [ ] **Step 2: Run; expected: FAIL (import error)**

- [ ] **Step 3: Implement**

  `normal_form` joins the leaf tokens of the syntax tree with one space, drops comments, redundant outer parentheses and a trailing comma before a closer, and rewrites plain string quotes to `"`. Text inside a string is kept exactly. JavaScript keeps the difference between `==` and `===`. Cap: 120 conditions and 120 accesses.

- [ ] **Step 4: Remove the COND, TERN, WHILE, INDEX and DEL cells; bump the version; run both test sets; commit**

  `git commit -m "feat(function-facts): record every condition, keyed reads and deletes"`

### Task 6: Errors and implicit returns (A9, A10, A11)

**Files:** create `src/aletheore/function_facts/errors.py`, `src/tests/test_function_facts_errors.py`; modify `model.py`, `engine.py`, `spec.py`, `langs/*.py`

**Interfaces:**

- Produces:

```python
@dataclass(frozen=True)
class ErrorFact:
    line: int
    type: str          # as written; "" for a bare catch
    how: str           # "raised" | "returned" | "swallowed" | "translated" | "retried" | "handled"
    to: str = ""       # for "translated": the error it becomes
```

- `FunctionFacts.errors: tuple[ErrorFact, ...] = ()`; `raises` is unchanged

- [ ] **Step 1: Write the failing tests**

```python
CASES = [
    ("a.py", "try:\n    g()\nexcept KeyError:\n    pass", ("KeyError", "swallowed", "")),
    ("a.py", "try:\n    g()\nexcept KeyError:\n    log(1)", ("KeyError", "handled", "")),
    ("a.py", "try:\n    g()\nexcept KeyError as e:\n    raise ApiError() from e", ("KeyError", "translated", "ApiError")),
    ("a.go", 'if err != nil { return fmt.Errorf("load: %w", err) }', ("fmt.Errorf", "returned", "")),
    ("a.go", "_ = g()", ("", "swallowed", "")),
    ("a.rs", "return Err(MyErr::Bad);", ("MyErr::Bad", "returned", "")),
    ("a.rs", "g().ok();", ("", "swallowed", "")),
    ("a.c", "return -EINVAL;", ("EINVAL", "returned", "")),
]
def test_a_retry_loop_is_retried():
    assert errors("for i in range(3):\n  try:\n    return g()\n  except IOError:\n    time.sleep(1)") == [("IOError", "retried", "")]
def test_ruby_last_expression_is_a_return(): assert returns('def f\n  { a: "x" }\nend') == ['{ a: "x" }']
```

  Add the empty-catch, handled and translated cases in every other language that has exceptions.

- [ ] **Step 2: Run; expected: FAIL**

- [ ] **Step 3: Implement**

  A handler with no statements, or only comments, `pass` or a bare return, is `swallowed`. A handler directly inside a loop that only continues or sleeps, where the `try` body leaves the loop, is `retried`; any other handler that only continues is `swallowed`. One that logs is `handled`. Go: a returned call to `errors.New`, `fmt.Errorf`, a name starting `Err`, or the checked `err` itself. `_ = g()` counts only when the call graph resolves `g` to a function whose last result is `error`; otherwise nothing is recorded. Rust: `Err(...)`, `?` as `returned` with type `""`, and `.ok()` or `let _ =` on a call as `swallowed`. C: a returned negative `E...` constant. Ruby sets `tail_returns`; `_tail_return` also covers Kotlin, Swift and C# expression bodies where Task 1 found them lost.

- [ ] **Step 4: Remove the EMPTYCATCH, RETERR, RET and EXPR cells; bump the version; run both test sets; commit**

  `git commit -m "feat(function-facts): record how errors are raised, returned and swallowed"`

### Task 7: Where a call runs (A13, A14, A15, A16)

**Files:** modify `conditions.py`, `model.py`, `engine.py`, `resolve.py`, `langs/*.py`; test `src/tests/test_function_facts_context.py`

**Interfaces:**

- Produces: `Context(kind: str, text: str)`, `kind` one of `"if"`, `"else"`, `"case"`, `"loop"`, `"transaction"`, `"lock"`, `"cleanup"`, `"try"`, `"catch"`
- `Call.context: tuple[Context, ...] = ()`, outermost first; `Call.when` keeps its meaning
- `Call.mode: str = ""`, one of `""`, `"awaited"`, `"spawned"`, `"deferred"`, `"detached"`
- `FunctionFacts.is_async: bool = False`

- [ ] **Step 1: Write the failing tests**

```python
def test_the_whole_chain_is_kept():
    assert kinds("for i in x:\n  if a:\n    if b:\n      go()") == ["loop", "if", "if"]

def test_go_initialiser_is_not_in_the_else():
    call = go_call("if err := g(); err != nil { return err }", "g")
    assert call.when == "" and call.context == ()

def test_transaction_and_lock(language): assert "transaction" in kinds_of("save") and "lock" in kinds_of("bump")
def test_defer_and_finally_are_cleanup(language): assert kinds_of("close")[-1] == "cleanup"
def test_missing_await_is_detached(language): assert mode_of("send_mail") == "detached"
def test_an_unknown_callee_is_never_called_detached(): assert mode_of("lib.maybe_async") == ""
```

- [ ] **Step 2: Run; expected: FAIL**

- [ ] **Step 3: Implement**

  `call_context(node, spec, src, top) -> tuple[Context, ...]` replaces `_enclosing_branch`, which becomes a reading of its last `if` or `else`. A child inside a branch's `initializer` field is outside that branch. `transaction` and `lock` are recognised from the enclosing block's call or `with` target ending in `transaction`, `atomic`, `begin`, `lock`, `synchronized` or `mutex`, matched case-insensitively on the last name part, plus Java `synchronized` and C# `lock`. Go `Lock()` followed by `defer Unlock()` covers the rest of that block. `detached` is set only in `attach_callees`: the callee is resolved, is async, and the call is neither awaited, returned, assigned nor passed on. Kotlin and Swift calls are never `detached`, because the compiler rejects or awaits them.

- [ ] **Step 4: Remove the NESTED and ASYNC cells; bump the version; run both test sets plus `tests/test_function_facts_when.py`; commit**

  `git commit -m "feat(function-facts): full context and async mode for each call"`

### Task 8: Say what was not read (A17, A20)

**Files:** modify `model.py`, `engine.py`, `build.py`, `scan.py`, `retrieve.py`; test `src/tests/test_function_facts_completeness.py`

**Interfaces:**

- Produces: `FileFacts.skipped: str = ""`, one of `""`, `"too_large"`, `"minified"`, `"unreadable"`, `"failed"`
- `gaps(fn: FunctionFacts) -> tuple[str, ...]` in `model.py`: the sorted reasons a function is not complete, taken from `flags`; empty means complete
- `_skip(source: bytes) -> str` in `build.py` returns the reason, or `""`

- [ ] **Step 1: Write the failing tests**

```python
def test_a_long_function_is_bounded_and_says_so():
    fn = facts("def f():\n" + "    g(1)\n" * 5000).functions[0]
    assert len(fn.calls) == 160 and dict(fn.omitted)["calls"] == 4840 and "truncated" in gaps(fn)

def test_a_syntax_error_keeps_the_other_functions():
    f = facts("def a():\n    x()\n\ndef b(:\n    y()\n\ndef c():\n    z()\n")
    assert {"a", "c"} <= names(f) and f.partial

@pytest.mark.parametrize("content,reason", [(big, "too_large"), (minified, "minified"), (parser_raises, "failed")])
def test_a_skipped_file_is_listed_with_its_reason(content, reason):
    assert scan_one(content).skipped == reason and scan_one(content).functions == ()

def test_a_dynamic_call_marks_the_function(language): assert "dynamic" in gaps(fn_with_dynamic_call(language))
```

- [ ] **Step 2: Run; expected: FAIL**

- [ ] **Step 3: Implement**

  `dynamic` is already in `FLAGS`. Set it for `getattr` with a computed name, `eval`, `exec`, `obj[expr](...)`, `call_user_func`, `send` with a non-literal, and Java or C# `Method.invoke`. Consumers that iterate files (`retrieve.py`, `route_cards.py`, `constants.py`) must accept a file with no functions.

- [ ] **Step 4: Bump the version; run both test sets; commit**

  `git commit -m "feat(function-facts): report skipped files and incomplete functions"`

### Task 9: Code inside other files (A18, A19)

**Files:** create `src/aletheore/function_facts/embedded.py`, `src/tests/test_function_facts_embedded.py`; modify `build.py`, `scan.py`

**Interfaces:**

- Produces: `EMBEDDED_SUFFIXES = (".vue", ".svelte", ".erb", ".cshtml", ".razor", ".jsp", ".blade.php", ".ipynb")`
- `embedded_source(path: str, source: bytes) -> tuple[bytes, str, list[int] | None] | None`: code with everything else blanked, the language name, and a line map for notebooks only

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("path,source,callee,line", CASES)   # one case per suffix; two for .vue (js and ts)
def test_embedded_call_is_found_on_its_real_line(path, source, callee, line):
    assert (callee, line) in calls_of(extract(path, source))

def test_markup_is_never_read_as_code(path): assert "not_code" not in repr(extract(path, source))
def test_notebook_outputs_are_ignored(): assert "output_only" not in repr(extract("a.ipynb", NOTEBOOK))
def test_a_broken_notebook_is_skipped_as_failed(): assert extract("a.ipynb", b"{").skipped == "failed"
```

- [ ] **Step 2: Run; expected: FAIL**

- [ ] **Step 3: Implement**

  Blank with spaces and keep newlines, so lines and columns stay right. Regions: `<script>` (language from `lang`), `<% %>` and `<%= %>`, Razor `@{ }`, `@functions { }` and `@code { }`, JSP `<% %>`, `<%= %>` and `<%! %>`, Blade `@php ... @endphp`, `{{ }}` and `{!! !!}`. In notebooks, read the code cells and map each line back to its line in the file; lines starting with `%` or `!` are blanked. `source_files` filters on `Path.suffix`, so pass the new suffixes there and test `.blade.php` on the full name.

- [ ] **Step 4: Add the 8 suffixes to the construct matrix as extra rows for TOP and COND; run both test sets; commit**

  `git commit -m "feat(function-facts): read code in components, templates and notebooks"`

### Task 10: Gate

**Files:** create `src/tests/behavior/speed.md`; modify the spec's gap register

- [ ] **Step 1: Assert the matrix is empty of gaps**

```python
def test_no_known_gaps_remain(): assert KNOWN_GAPS == set()
```

- [ ] **Step 2: Measure**

  On the 26 labelled repositories, scan three times each at the commit before Task 3 and at the current one, with the cache cleared. Write the medians to `speed.md`. Pass: total at most 10% slower and no repository more than 20% slower. If it fails, profile and fix before going on.

- [ ] **Step 3: Check the existing cards**

  Render every function card in the 26 repositories at both commits. Expected differences: Go calls in an `if` initialiser, Ruby and expression-body returns, and files with a single constant. Anything else is a bug.

- [ ] **Step 4: Run the full test suite, mark rows A1 to A20 closed in the spec, and commit**

  `git commit -m "test: close gap group A"`

- [ ] **Step 5: Write plan 2 (effects and starting points) against the final register**

## Notes for later plans

- Plan 4: "value changed" for a credential has to compare the two sources in memory during the diff, since stored facts and hashes are redacted first.
- Plan 4: D5 (production calls linked to test code) needs test files left out of callee candidates unless the caller is a test.

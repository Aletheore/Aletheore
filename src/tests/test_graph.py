from pathlib import Path
from types import SimpleNamespace

import pytest

from aletheore.scanner.graph import (
    PY_LANGUAGE,
    _is_public_symbol,
    _is_nested_in_function,
    _read_and_parse,
    build_module_graph,
)
from tree_sitter import Parser
from conftest import symbol_names
from tests.symlinks import symlink_or_skip


def test_build_module_graph_parses_source_above_old_size_cap(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    source = b"#" * (2 * 1024 * 1024) + b"\ndef large_file_finding():\n    return 7\n"
    (repo / "large.py").write_bytes(source)

    modules, _graph, unparseable = build_module_graph(repo)

    assert [module["path"] for module in modules] == ["large.py"]
    assert unparseable == []
    assert "large_file_finding" in symbol_names(modules[0]["symbols"]["functions"])


def test_parser_reads_a_file_above_old_size_cap(tmp_path):
    path = tmp_path / "large.py"
    expected = b"def parsed_large_file():\n    return 1\n" + b"#" * (2 * 1024 * 1024)
    path.write_bytes(expected)

    source, tree = _read_and_parse(path, Parser(), PY_LANGUAGE)

    assert source == expected
    assert tree.root_node.has_error is False


@pytest.mark.parametrize(
    "extension",
    [".py", ".js", ".ts", ".java", ".kt", ".cs", ".go", ".php", ".rb", ".rs", ".swift", ".c", ".cpp"],
)
def test_every_supported_graph_language_reads_source_above_old_size_cap(tmp_path, extension):
    from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION

    path = tmp_path / f"large{extension}"
    expected = b" " * (2 * 1024 * 1024 + 1)
    path.write_bytes(expected)

    source, tree = _read_and_parse(path, Parser(), LANGUAGE_BY_EXTENSION[extension][1])

    assert len(source) == len(expected)
    assert tree.root_node.has_error is False


def test_build_module_graph_walks_the_repo_tree_only_once(tmp_path, monkeypatch):
    # Real perf bug found via audit: the Java, Kotlin and C# pre-passes
    # each called _iter_source_files(repo_path, ignored_paths) again -
    # the exact same full os.walk (each with its own internal
    # _nested_git_roots walk too) the main loop below them also performs -
    # unconditionally, even for a repo with none of those languages, and
    # never skipped by unchanged_modules (which only skips per-file
    # parsing). Measured live: ~35% of a real scan's wall time spent
    # re-walking for languages that aren't even present. One call is
    # correct and sufficient; each pre-pass should filter the one shared
    # list instead of re-walking the filesystem.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("def f():\n    return 1\n")
    (repo / "b.java").write_text("package com.example;\nclass B {}\n")
    (repo / "c.kt").write_text("package com.example\nclass C\n")
    (repo / "d.cs").write_text("namespace Example { class D {} }\n")

    from aletheore.scanner import graph as graph_module

    real_iter_source_files = graph_module._iter_source_files
    call_count = 0

    def _counting_iter_source_files(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return real_iter_source_files(*args, **kwargs)

    monkeypatch.setattr(graph_module, "_iter_source_files", _counting_iter_source_files)

    modules, _graph, _unparseable = build_module_graph(repo)

    assert call_count == 1
    assert {m["path"] for m in modules} >= {"a.py", "b.java", "c.kt", "d.cs"}


def test_build_module_graph_survives_invalid_utf8_in_one_file(tmp_path):
    """Regression test for docs/audits/Claude_Audit.md finding #17: every
    extractor decodes byte-slices with the plain .decode() (no errors=),
    so one invalid-UTF-8 byte anywhere - an ordinary occurrence in real C/C++
    code with non-English author names in a comment, since C predates UTF-8
    - used to abort the entire repo scan with an unhandled
    UnicodeDecodeError, taking down every other, unrelated file with it."""
    repo = tmp_path / "repo"
    repo.mkdir()
    bad = b"/* Copyright \xe9 2019 Some Author */\nint foo(int x) {\n    return x;\n}\n"
    (repo / "bad.c").write_bytes(bad)
    (repo / "good.py").write_text("def ok():\n    return 1\n")

    modules, _graph, _unparseable = build_module_graph(repo)

    module_paths = {m["path"] for m in modules}
    assert "good.py" in module_paths


def make_python_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    app = repo / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (app / "config.py").write_text("SETTING = 1\n\ndef load():\n    return SETTING\n")
    (app / "auth.py").write_text(
        "from app import config\n\n\ndef login():\n    return config.load()\n\n\nclass AuthError(Exception):\n    pass\n"
    )
    (app / "routes.py").write_text("from app.auth import login\n\ndef handle():\n    return login()\n")
    return repo


def test_build_module_graph_extracts_python_imports_and_symbols(tmp_path):
    repo = make_python_repo(tmp_path)
    modules, dependency_graph, unparseable = build_module_graph(repo)

    by_path = {m["path"]: m for m in modules}
    assert "app/auth.py" in by_path
    auth = by_path["app/auth.py"]
    assert "app/config.py" in auth["imports"]
    assert "login" in symbol_names(auth["symbols"]["functions"])
    assert "AuthError" in symbol_names(auth["symbols"]["classes"])

    config = by_path["app/config.py"]
    assert "app/auth.py" in config["imported_by"]

    assert unparseable == []


def test_build_module_graph_records_symbol_line_bounds(tmp_path):
    repo = make_python_repo(tmp_path)
    modules, _, _ = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}
    auth = by_path["app/auth.py"]

    login_fn = next(f for f in auth["symbols"]["functions"] if f["name"] == "login")
    assert login_fn["start_line"] == 4
    assert login_fn["end_line"] == 5
    assert login_fn["params"] == "()"

    auth_error_cls = next(c for c in auth["symbols"]["classes"] if c["name"] == "AuthError")
    assert auth_error_cls["start_line"] == 8
    assert auth_error_cls["end_line"] == 9
    # Classes have no parameter list - unlike functions, params is always
    # None for them, not an empty string.
    assert auth_error_cls.get("params") is None


def test_symbol_entry_omits_empty_fields_and_keeps_the_rest(tmp_path):
    # EVIDENCE_VERSION 0.8.1 (docs/AIR-SCHEMA.md): docstring, return_type and
    # params are left out when null and is_pure_declaration when false;
    # name, line bounds and is_public are always present.
    (tmp_path / "a.py").write_text("def f():\n    pass\n\ndef g(x: int) -> str:\n    \"\"\"Doc.\"\"\"\n    return ''\n")
    modules, _, _ = build_module_graph(tmp_path)
    f, g = modules[0]["symbols"]["functions"]
    assert set(f) == {"name", "start_line", "end_line", "params", "is_public"}
    assert f["params"] == "()" and f["is_public"] is True
    assert set(g) == {"name", "start_line", "end_line", "params", "docstring", "return_type", "is_public"}
    assert (g["docstring"], g["return_type"]) == ("Doc.", "str")


def test_python_extracts_docstring_and_return_type(tmp_path):
    (tmp_path / "a.py").write_text(
        'def greet(name: str) -> str:\n    """Return a greeting."""\n    return f"hi {name}"\n'
    )
    modules, _, _ = build_module_graph(tmp_path)
    func = modules[0]["symbols"]["functions"][0]
    assert func["docstring"] == "Return a greeting."
    assert func["return_type"] == "str"


def test_python_function_with_no_docstring_or_annotation_gets_none(tmp_path):
    (tmp_path / "a.py").write_text("def f(x):\n    return x\n")
    modules, _, _ = build_module_graph(tmp_path)
    func = modules[0]["symbols"]["functions"][0]
    assert func.get("docstring") is None
    assert func.get("return_type") is None


def test_python_class_docstring_is_extracted(tmp_path):
    (tmp_path / "a.py").write_text(
        'class Greeter:\n    """Greets people."""\n\n    def greet(self):\n        pass\n'
    )
    modules, _, _ = build_module_graph(tmp_path)
    cls = modules[0]["symbols"]["classes"][0]
    assert cls["docstring"] == "Greets people."


def test_python_first_statement_not_a_string_is_not_treated_as_docstring(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    x = 1\n    return x\n")
    modules, _, _ = build_module_graph(tmp_path)
    func = modules[0]["symbols"]["functions"][0]
    assert func.get("docstring") is None


@pytest.mark.parametrize("name,language,expected", [
    ("get_user", "python", True),
    ("_internal_helper", "python", False),
    ("__dunder__", "python", False),
    ("GetUser", "go", True),
    ("getUser", "go", False),
    ("getUser", "javascript", True),
    ("PublicMethod", "csharp", True),
    ("privateMethod", "csharp", True),
    ("save", "ruby", True),
    ("_looks_private_but_ruby_has_no_naming_convention", "ruby", True),
])
def test_is_public_symbol(name, language, expected):
    assert _is_public_symbol(name, language) is expected


def test_python_underscore_prefixed_function_is_marked_private(tmp_path):
    (tmp_path / "a.py").write_text("def _helper():\n    pass\n\ndef public_fn():\n    pass\n")
    modules, _, _ = build_module_graph(tmp_path)
    by_name = {f["name"]: f for f in modules[0]["symbols"]["functions"]}
    assert by_name["_helper"]["is_public"] is False
    assert by_name["public_fn"]["is_public"] is True


def test_python_closure_defined_inside_a_function_is_not_marked_public(tmp_path):
    # Caught via dogfooding `aletheore docs` against this repo's own scanner code:
    # nested helper functions like graph.py's own `walk`/`text` closures were being
    # extracted as if they were top-level public symbols.
    (tmp_path / "a.py").write_text(
        "def outer():\n    def inner():\n        pass\n    return inner\n\ndef top_level():\n    pass\n"
    )
    modules, _, _ = build_module_graph(tmp_path)
    by_name = {f["name"]: f for f in modules[0]["symbols"]["functions"]}
    assert by_name["inner"]["is_public"] is False
    assert by_name["outer"]["is_public"] is True
    assert by_name["top_level"]["is_public"] is True


def test_python_method_inside_a_class_is_not_treated_as_nested_in_a_function(tmp_path):
    (tmp_path / "a.py").write_text("class Widget:\n    def render(self):\n        pass\n")
    modules, _, _ = build_module_graph(tmp_path)
    method = modules[0]["symbols"]["functions"][0]
    assert method["is_public"] is True


def test_parent_walk_limit_fails_closed_for_an_unusually_deep_chain(monkeypatch):
    import aletheore.scanner.graph as graph_module

    monkeypatch.setattr(graph_module, "_MAX_ANCESTOR_HOPS", 3)
    ancestors = [SimpleNamespace(type="block", parent=None) for _ in range(5)]
    for current, parent in zip(ancestors, ancestors[1:]):
        current.parent = parent
    symbol = SimpleNamespace(parent=ancestors[0])

    assert _is_nested_in_function(symbol) is True


def test_javascript_named_function_nested_in_an_arrow_function_is_not_public(tmp_path):
    # The gap the original nesting fix missed: _is_nested_in_function only
    # recognized named function/method ancestors. A named function whose
    # ONLY enclosing container is an anonymous arrow function (no named
    # function anywhere further up - e.g. `const outer = () => { ... }`,
    # or the extremely common `useEffect(() => { function handler(){} })`
    # pattern) had no matching ancestor at all and was still marked public.
    (tmp_path / "a.js").write_text(
        "const outer = () => {\n  function inner() { return 1; }\n};\n\nfunction topLevel() {}\n"
    )
    modules, _, _ = build_module_graph(tmp_path)
    by_name = {f["name"]: f for f in modules[0]["symbols"]["functions"]}
    assert by_name["inner"]["is_public"] is False
    assert by_name["topLevel"]["is_public"] is True


def test_javascript_class_nested_in_a_function_expression_is_not_public(tmp_path):
    (tmp_path / "a.js").write_text(
        "const factory = function() {\n  class Local {}\n  return Local;\n};\n"
    )
    modules, _, _ = build_module_graph(tmp_path)
    cls = modules[0]["symbols"]["classes"][0]
    assert cls["is_public"] is False


def test_build_module_graph_normalizes_multiline_function_signatures(tmp_path):
    # A signature reformatted across multiple lines (wrapped for length,
    # extra indentation) must diff identically to its single-line
    # equivalent - this is what makes "did the signature actually change"
    # detection resilient to pure formatting changes.
    repo = tmp_path / "repo"
    app = repo / "app"
    app.mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (app / "billing.py").write_text(
        "def get_billing(\n"
        "    user_id: int,\n"
        "    include_history: bool = False,\n"
        ") -> dict:\n"
        "    return {}\n"
    )
    modules, _, _ = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}
    billing_fn = next(f for f in by_path["app/billing.py"]["symbols"]["functions"] if f["name"] == "get_billing")
    assert billing_fn["params"] == "( user_id: int, include_history: bool = False, )"


def test_build_module_graph_dependency_edges(tmp_path):
    repo = make_python_repo(tmp_path)
    _, dependency_graph, _ = build_module_graph(repo)
    edges = {tuple(edge) for edge in dependency_graph["edges"]}
    assert ("app/auth.py", "app/config.py") in edges
    assert ("app/routes.py", "app/auth.py") in edges


def test_build_module_graph_records_unparseable_files(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "helper.scala").write_text("def hi(): Unit = {}\n")
    modules, _, unparseable = build_module_graph(repo)
    assert modules == []
    assert unparseable == [{"path": "helper.scala", "reason": "no grammar registered for .scala"}]


def test_build_module_graph_does_not_apply_a_source_size_cap(tmp_path, monkeypatch):
    import aletheore.source_io as source_io

    monkeypatch.setattr(source_io, "MAX_SOURCE_FILE_BYTES", 12)
    (tmp_path / "large.py").write_text("def large():\n    pass\n")

    modules, _graph, unparseable = build_module_graph(tmp_path)

    assert [module["path"] for module in modules] == ["large.py"]
    assert unparseable == []


def test_build_module_graph_records_every_ungrammared_language(tmp_path):
    """Issue #1370: these languages are source, just not parseable here.

    Only `.m`, `.mm` and `.scala` were reported, so a Dart or Elixir repo was
    scanned as if those files did not exist and `unparseable_files` stayed
    empty. Each extension is checked individually so a later edit to the set
    cannot drop one silently.
    """
    extensions = [
        ".m", ".mm", ".scala", ".dart", ".ex", ".exs", ".lua", ".zig",
        ".hs", ".clj", ".cljs", ".cljc", ".erl", ".jl",
        ".ml", ".mli", ".nim", ".cr", ".gleam", ".elm", ".groovy", ".sol",
        ".vb", ".hrl", ".lhs",
    ]
    repo = tmp_path / "repo"
    repo.mkdir()
    for index, suffix in enumerate(extensions):
        (repo / f"file{index}{suffix}").write_text("placeholder source\n")
    modules, _, unparseable = build_module_graph(repo)
    reported = {entry["path"] for entry in unparseable}
    for index, suffix in enumerate(extensions):
        assert f"file{index}{suffix}" in reported, suffix
    assert len(unparseable) == len(extensions)
    assert modules == []
    for entry in unparseable:
        assert entry["reason"].startswith("no grammar registered for ")


def test_build_module_graph_does_not_report_data_or_docs_as_source(tmp_path):
    """The counterpart: a .json or .md file is not an unparseable *language*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("package.json", "README.md", "data.csv", "notes.txt"):
        (repo / name).write_text("x\n")
    modules, _, unparseable = build_module_graph(repo)
    assert modules == []
    assert unparseable == []


def test_build_module_graph_extracts_javascript_imports(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.js").write_text("export function add(a, b) { return a + b; }\n")
    (repo / "index.js").write_text(
        "import { add } from './utils';\n\nfunction main() { return add(1, 2); }\n"
    )
    modules, dependency_graph, unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}
    assert "index.js" in by_path
    assert "utils.js" in by_path["index.js"]["imports"]
    add_fn = next(f for f in by_path["utils.js"]["symbols"]["functions"] if f["name"] == "add")
    assert add_fn["params"] == "(a, b)"
    assert unparseable == []


def test_build_module_graph_typescript_import_equals_require_resolves(tmp_path):
    # audit finding 32: "import foo = require('./foo');" (TypeScript's
    # import-equals form) is still an import_statement node, but has no
    # "source" field at all - the path lives inside a nested
    # import_require_clause instead, a declaration form distinct from the
    # separate call_expression-based require() handling. Without this, the
    # whole statement silently produced zero imports.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.ts").write_text("export function add(a: number, b: number) { return a + b; }\n")
    (repo / "index.ts").write_text(
        "import utils = require('./utils');\n\nfunction main() { return utils.add(1, 2); }\n"
    )

    modules, dependency_graph, unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}

    assert "utils.ts" in by_path["index.ts"]["imports"]
    assert ["index.ts", "utils.ts"] in dependency_graph["edges"]
    assert unparseable == []


def test_build_module_graph_python_file_that_imports_itself_is_not_its_own_dependent(tmp_path):
    # audit finding 35: dead_code.py's unreachable-file test is
    # `if not module.get("imported_by", [])` - a Python file that happens
    # to statically self-import (an absolute "import pkg.mod" from inside
    # pkg/mod.py itself) used to get a non-empty imported_by purely from
    # itself, silently escaping dead-code detection even if genuinely
    # unused by everything else. Every other language branch already
    # guards against this; Python's didn't.
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "mod.py").write_text("import pkg.mod\n\ndef helper():\n    pass\n")

    modules, dependency_graph, unparseable = build_module_graph(repo)
    mod = next(m for m in modules if m["path"] == "pkg/mod.py")

    assert mod["imports"] == []
    assert mod["imported_by"] == []
    assert dependency_graph["edges"] == []
    assert unparseable == []


def test_build_module_graph_javascript_file_that_requires_itself_is_not_its_own_dependent(tmp_path):
    # Same guard as the Python case just above, for the JS/TS branch - see
    # its comment for the dead_code.py consequence (audit finding 35).
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "self.js").write_text("const me = require('./self');\n\nfunction helper() {}\n")

    modules, dependency_graph, unparseable = build_module_graph(repo)
    mod = next(m for m in modules if m["path"] == "self.js")

    assert mod["imports"] == []
    assert mod["imported_by"] == []
    assert dependency_graph["edges"] == []
    assert unparseable == []


def test_build_module_graph_extracts_commonjs_reexports_and_dynamic_imports(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "foo.js").write_text("export const foo = 1;\n")
    (repo / "baz.js").write_text("export const baz = 2;\n")
    (repo / "qux.js").write_text("export const qux = 3;\n")
    (repo / "consumer.js").write_text(
        "const foo = require('./foo');\n"
        "export { baz } from './baz';\n"
        "export * from './qux';\n"
        "async function load() { return import('./foo'); }\n"
    )

    modules, dependency_graph, unparseable = build_module_graph(repo)
    consumer = next(module for module in modules if module["path"] == "consumer.js")

    assert consumer["imports"] == ["foo.js", "baz.js", "qux.js"]  # a repeated target is listed once
    assert ["consumer.js", "foo.js"] in dependency_graph["edges"]
    assert ["consumer.js", "baz.js"] in dependency_graph["edges"]
    assert ["consumer.js", "qux.js"] in dependency_graph["edges"]
    assert unparseable == []


def test_javascript_extracts_jsdoc_comment(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.js").write_text(
        "/**\n * Adds two numbers.\n */\nfunction add(a, b) {\n  return a + b;\n}\n"
    )
    modules, _, _ = build_module_graph(repo)
    func = modules[0]["symbols"]["functions"][0]
    assert func["docstring"] == "Adds two numbers."


def test_javascript_extracts_jsdoc_comment_on_exported_function(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.js").write_text(
        "/**\n * Adds two numbers.\n */\nexport function add(a, b) {\n  return a + b;\n}\n"
    )
    modules, _, _ = build_module_graph(repo)
    func = modules[0]["symbols"]["functions"][0]
    assert func["docstring"] == "Adds two numbers."


def test_javascript_function_with_no_leading_comment_gets_none(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.js").write_text("function add(a, b) {\n  return a + b;\n}\n")
    modules, _, _ = build_module_graph(repo)
    assert modules[0]["symbols"]["functions"][0].get("docstring") is None


def test_javascript_plain_line_comment_is_not_treated_as_jsdoc(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.js").write_text("// just a note\nfunction add(a, b) {\n  return a + b;\n}\n")
    modules, _, _ = build_module_graph(repo)
    assert modules[0]["symbols"]["functions"][0].get("docstring") is None


def test_typescript_extracts_return_type(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.ts").write_text("function add(a: number, b: number): number {\n  return a + b;\n}\n")
    modules, _, _ = build_module_graph(repo)
    assert modules[0]["symbols"]["functions"][0]["return_type"] == "number"


def test_build_module_graph_skips_non_source_files_silently(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")
    (repo / "data.json").write_text("{}")
    (repo / "logo.png").write_bytes(b"\x89PNG")
    (repo / "notes.md").write_text("# hi")
    modules, _, unparseable = build_module_graph(repo)
    assert unparseable == []
    assert {m["path"] for m in modules} == {"main.py"}


def test_build_module_graph_ignores_cache_and_build_dirs(tmp_path):
    repo = tmp_path / "repo"
    cache = repo / ".mypy_cache" / "3.12"
    cache.mkdir(parents=True)
    (cache / "module.data.json").write_text("{}")
    (repo / "dist").mkdir()
    (repo / "dist" / "bundle.js").write_text("console.log(1)")
    (repo / "main.py").write_text("x = 1\n")
    modules, _, unparseable = build_module_graph(repo)
    assert unparseable == []
    assert {m["path"] for m in modules} == {"main.py"}


def test_build_module_graph_ignores_nested_git_worktree(tmp_path):
    # Same real-world bug as test_detect.py's version of this test: a linked git
    # worktree is a directory (any name) containing its own `.git` file, and its
    # contents duplicated every real module in a live scan (confirmed: 203 of 492
    # modules were `.claude/worktrees/<name>/`-prefixed duplicates of real files).
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    worktree = repo / "some-custom-worktree-name"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/some-custom-worktree-name\n")
    (worktree / "main.py").write_text("x = 1\ny = 2\n")

    modules, _, unparseable = build_module_graph(repo)
    assert unparseable == []
    assert {m["path"] for m in modules} == {"main.py"}


def test_python_source_roots_returns_a_sorted_deterministic_list(tmp_path):
    # Built via a set (roots.add(...) while walking the tree), which iterates
    # in an order that depends on Path hashing - stable within one process
    # but not guaranteed across separate interpreter runs (PYTHONHASHSEED is
    # randomized per-process by default). Confirmed empirically: 12 separate
    # `aletheore scan` invocations of the same repo split 6/6 between two
    # different absolute-import resolutions. _resolve_python_module tries
    # roots in order and returns on the first match, so an unsorted roots
    # list makes an ambiguous import (resolvable via more than one root)
    # resolve differently run to run. Sorting can't know which root a real
    # `python` interpreter would actually prefer, but it does make the same
    # repo always produce the same answer.
    from aletheore.scanner.graph import _python_source_roots

    repo = tmp_path / "repo"
    for project, module in (("src", "pkg"), ("app", "pkg2")):
        pkg_dir = repo / project / module
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text("")
        (pkg_dir / "mod.py").write_text("x = 1\n")

    roots = _python_source_roots(repo)

    assert roots == sorted(roots, key=lambda p: (len(p.parts), str(p)))
    assert roots == [repo, repo / "app", repo / "src"]


def test_ambiguous_absolute_import_is_flagged_inferred(tmp_path):
    # Same two-project monorepo shape as the sorted-roots test above, but this
    # time the same dotted path ("shared.util") genuinely exists under both
    # source roots - a real tiebreak, not just multiple roots existing. The
    # edge still resolves (to whichever root sorts first, same determinism as
    # above), but import_confidence must record that a choice was made among
    # more than one real candidate, not presented as a certain resolution.
    repo = tmp_path / "repo"
    for project in ("app", "src"):
        pkg_dir = repo / project / "shared"
        pkg_dir.mkdir(parents=True)
        (pkg_dir / "__init__.py").write_text("")
        (pkg_dir / "util.py").write_text("x = 1\n")
    (repo / "main.py").write_text("import shared.util\n")

    modules, _graph, _unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}

    main = by_path["main.py"]
    assert main["imports"] == ["app/shared/util.py"]
    assert main["import_confidence"] == {"app/shared/util.py": "inferred"}


def test_unambiguous_absolute_import_gets_no_confidence_entry(tmp_path):
    # The overwhelmingly common case (single source root, or a dotted path
    # only one root can resolve) must cost nothing - no import_confidence
    # key for the edge, and no import_confidence field on the module at all.
    repo = tmp_path / "repo"
    pkg_dir = repo / "shared"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("")
    (pkg_dir / "util.py").write_text("x = 1\n")
    (repo / "main.py").write_text("import shared.util\n")

    modules, _graph, _unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}

    main = by_path["main.py"]
    assert main["imports"] == ["shared/util.py"]
    assert "import_confidence" not in main


def test_build_module_graph_import_resolution_ignores_nested_git_worktree(tmp_path):
    # A different layer of the same real bug as
    # test_build_module_graph_ignores_nested_git_worktree above: that test
    # covers _iter_source_files (which files get scanned as modules at all);
    # this one covers _python_source_roots, a separate function that used a
    # raw, unfiltered rglob("__init__.py") to find valid absolute-import
    # roots. A worktree's own __init__.py chain got added as a second, bogus
    # root even though _iter_source_files never scanned the worktree's files
    # as modules - and since roots is an unordered set, resolving an
    # absolute import could nondeterministically pick the bogus worktree
    # root over the real one. A real file's own import then resolved to the
    # worktree's (never-scanned, nonexistent-as-a-module) duplicate path
    # instead of the real target, so the real target's imported_by stayed
    # empty and it was wrongly flagged as dead code - confirmed via a real
    # self-scan (github-app/app_server/main.py's own imports of its sibling
    # webhook handlers and API routers all resolved this way).
    repo = tmp_path / "repo"
    repo.mkdir()
    pkg = repo / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "real.py").write_text("def f():\n    pass\n")
    (repo / "main.py").write_text("from pkg.real import f\n")

    worktree = repo / "some-worktree"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/some-worktree\n")
    worktree_pkg = worktree / "pkg"
    worktree_pkg.mkdir()
    (worktree_pkg / "__init__.py").write_text("")
    (worktree_pkg / "real.py").write_text("def f():\n    pass\n")

    modules, _, _ = build_module_graph(repo)
    real_module = next(m for m in modules if m["path"] == "pkg/real.py")
    assert real_module["imported_by"] == ["main.py"]


def test_build_module_graph_does_not_follow_a_symlinked_file_outside_the_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside.py").write_text("def outside():\n    pass\n")
    symlink_or_skip(repo / "linked.py", tmp_path / "outside.py")
    (repo / "main.py").write_text("x = 1\n")

    modules, _, unparseable = build_module_graph(repo)

    assert unparseable == []
    assert {m["path"] for m in modules} == {"main.py"}


def test_build_module_graph_does_not_descend_into_a_symlinked_directory_outside_the_repo(tmp_path):
    # A symlinked directory isn't itself is_file(), so a naive per-path check
    # alone doesn't protect against it - Path.rglob("*") still recurses through
    # a symlinked directory's contents by default, parsing real files outside
    # the repo as if they were part of it.
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "module.py").write_text("def outside():\n    pass\n")
    symlink_or_skip(repo / "linked_dir", tmp_path / "outside")
    (repo / "main.py").write_text("x = 1\n")

    modules, _, unparseable = build_module_graph(repo)

    assert unparseable == []
    assert {m["path"] for m in modules} == {"main.py"}


def test_build_module_graph_extracts_typescript_imports(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "utils.ts").write_text(
        "export function add(a: number, b: number): number { return a + b; }\n"
    )
    (repo / "index.ts").write_text(
        "import { add } from './utils';\n\nfunction main(): number { return add(1, 2); }\n"
    )
    modules, dependency_graph, unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}
    assert "index.ts" in by_path
    assert "utils.ts" in by_path["index.ts"]["imports"]
    assert "add" in symbol_names(by_path["utils.ts"]["symbols"]["functions"])
    add_fn = next(f for f in by_path["utils.ts"]["symbols"]["functions"] if f["name"] == "add")
    assert add_fn["params"] == "(a: number, b: number)"
    assert unparseable == []


def test_build_module_graph_resolves_relative_imports(tmp_path):
    repo = tmp_path / "repo"
    app = repo / "app"
    routers = app / "routers"
    services = app / "services"
    routers.mkdir(parents=True)
    services.mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (routers / "__init__.py").write_text("")
    (services / "__init__.py").write_text("")
    (app / "shared.py").write_text("def toplevel():\n    pass\n")
    (services / "sessions.py").write_text(
        "def collect_session_screenshots():\n    pass\n"
    )
    (routers / "helpers.py").write_text("def helper():\n    pass\n")
    (routers / "admin.py").write_text(
        "from ..services.sessions import collect_session_screenshots\n"
        "from . import helpers\n"
        "from .. import shared\n"
    )

    modules, dependency_graph, unparseable = build_module_graph(repo)

    by_path = {m["path"]: m for m in modules}
    admin_imports = by_path["app/routers/admin.py"]["imports"]

    assert "app/services/sessions.py" in admin_imports
    assert "app/routers/helpers.py" in admin_imports
    assert "app/shared.py" in admin_imports


def test_build_module_graph_relative_sibling_import_does_not_become_parent_package(tmp_path):
    repo = tmp_path / "repo"
    app = repo / "app"
    routers = app / "routers"
    routers.mkdir(parents=True)
    (app / "__init__.py").write_text("")
    (routers / "__init__.py").write_text("")
    (routers / "helpers.py").write_text("def helper():\n    pass\n")
    (routers / "admin.py").write_text("from . import helpers\n")

    modules, dependency_graph, unparseable = build_module_graph(repo)

    by_path = {m["path"]: m for m in modules}
    admin_imports = by_path["app/routers/admin.py"]["imports"]

    # a naive fix could turn "from . import helpers" (current package) into an
    # accidental "from .. import helpers" (parent package) if it inserts an extra
    # separator dot on top of the dot already present in "." - this must resolve
    # to the sibling module, not to app/__init__.py (the parent package)
    assert "app/routers/helpers.py" in admin_imports


def test_build_module_graph_resolves_absolute_imports_in_a_monorepo(tmp_path):
    # A monorepo can hold multiple independent Python projects, each with its own
    # top-level package one directory below the scanned root (repo/service_a/pkg_a/,
    # repo/service_b/pkg_b/) rather than directly inside it (repo/app/). Absolute
    # imports inside each project must resolve against that project's own root, not
    # the scanned repo root itself.
    repo = tmp_path / "repo"

    service_a = repo / "service_a"
    pkg_a = service_a / "pkg_a"
    pkg_a.mkdir(parents=True)
    (pkg_a / "__init__.py").write_text("")
    (pkg_a / "config.py").write_text("SETTING = 1\n")
    (pkg_a / "main.py").write_text("from pkg_a.config import SETTING\n")

    service_b = repo / "service_b"
    pkg_b = service_b / "pkg_b"
    pkg_b.mkdir(parents=True)
    (pkg_b / "__init__.py").write_text("")
    (pkg_b / "utils.py").write_text("def helper():\n    pass\n")
    (pkg_b / "app.py").write_text("import pkg_b.utils\n")

    modules, dependency_graph, unparseable = build_module_graph(repo)

    by_path = {m["path"]: m for m in modules}
    assert "service_a/pkg_a/config.py" in by_path["service_a/pkg_a/main.py"]["imports"]
    assert "service_b/pkg_b/utils.py" in by_path["service_b/pkg_b/app.py"]["imports"]


def test_build_module_graph_reuses_unchanged_modules_instead_of_reparsing(tmp_path, monkeypatch):
    # The whole point of unchanged_modules: a file whose content is known
    # not to have changed since it was last extracted should never be
    # handed to tree-sitter again - proven here by making parsing that
    # specific file raise, and confirming build_module_graph still
    # succeeds using the cached dict instead.
    repo = make_python_repo(tmp_path)

    from aletheore.scanner import graph as graph_module

    real_parser_class = graph_module.Parser

    class _FailingOnAuthParser:
        def __init__(self):
            self._inner = real_parser_class()

        @property
        def language(self):
            return self._inner.language

        @language.setter
        def language(self, value):
            self._inner.language = value

        def parse(self, source):
            # "AuthError" is unique to app/auth.py's own content - unlike
            # e.g. "login" (which routes.py's legitimate, still-parsed
            # content also references), this can't false-positive on a
            # different file that's correctly still being parsed.
            if callable(source):
                chunks = []
                offset = 0
                while chunk := source(offset, (0, 0)):
                    chunks.append(chunk)
                    offset += len(chunk)
                source = b"".join(chunks)
            if b"AuthError" in source:
                raise AssertionError("app/auth.py should not be re-parsed - it's in unchanged_modules")
            return self._inner.parse(source)

    monkeypatch.setattr(graph_module, "Parser", _FailingOnAuthParser)

    cached_auth_module = {
        "path": "app/auth.py",
        "language": "python",
        "imports": ["app/config.py"],
        "imported_by": [],
        "symbols": {
            "functions": [{"name": "login", "start_line": 4, "end_line": 5}],
            "classes": [{"name": "AuthError", "start_line": 8, "end_line": 9}],
        },
    }

    modules, dependency_graph, unparseable = build_module_graph(
        repo, unchanged_modules={"app/auth.py": cached_auth_module}
    )

    by_path = {m["path"]: m for m in modules}
    assert by_path["app/auth.py"] is cached_auth_module
    assert unparseable == []


def test_build_module_graph_unchanged_modules_still_contribute_edges_and_imported_by(tmp_path):
    repo = make_python_repo(tmp_path)
    cached_auth_module = {
        "path": "app/auth.py",
        "language": "python",
        "imports": ["app/config.py"],
        "imported_by": [],
        "symbols": {
            "functions": [{"name": "login", "start_line": 4, "end_line": 5}],
            "classes": [{"name": "AuthError", "start_line": 8, "end_line": 9}],
        },
    }

    modules, dependency_graph, _ = build_module_graph(repo, unchanged_modules={"app/auth.py": cached_auth_module})

    edges = {tuple(edge) for edge in dependency_graph["edges"]}
    assert ("app/auth.py", "app/config.py") in edges
    by_path = {m["path"]: m for m in modules}
    # imported_by is always recomputed fresh from every module's imports
    # (cached or not), never trusted from the cached dict's stale value.
    assert "app/routes.py" in by_path["app/auth.py"]["imported_by"]
    assert "app/auth.py" in by_path["app/config.py"]["imported_by"]


def test_build_module_graph_ignores_unchanged_modules_entry_for_a_deleted_file(tmp_path):
    repo = make_python_repo(tmp_path)
    stale_cached_module = {
        "path": "app/removed.py",
        "language": "python",
        "imports": [],
        "imported_by": [],
        "symbols": {"functions": [], "classes": []},
    }

    modules, _, _ = build_module_graph(repo, unchanged_modules={"app/removed.py": stale_cached_module})

    assert "app/removed.py" not in {m["path"] for m in modules}


def test_build_module_graph_without_unchanged_modules_is_unchanged(tmp_path):
    repo = make_python_repo(tmp_path)
    with_none = build_module_graph(repo, unchanged_modules=None)
    without_param = build_module_graph(repo)

    assert with_none == without_param


def test_build_module_graph_records_module_level_constants(tmp_path):
    """A file can export a whole public API without a def or a class.
    Flask's signals.py is ten `x = _signals.signal(...)` assignments; on
    functions+classes alone it looked like an empty module, so it got no wiki
    page and produced no chunk the search index could retrieve."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "signals.py").write_text(
        "from blinker import Namespace\n\n"
        "_signals = Namespace()\n"
        "template_rendered = _signals.signal('template-rendered')\n"
        "request_started = _signals.signal('request-started')\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    constants = next(m for m in modules if m["path"] == "signals.py")["symbols"]["constants"]
    names = {c["name"] for c in constants}
    assert {"template_rendered", "request_started"} <= names
    assert next(c for c in constants if c["name"] == "template_rendered")["is_public"] is True
    assert next(c for c in constants if c["name"] == "_signals")["is_public"] is False


def test_build_module_graph_constants_are_module_level_only(tmp_path):
    """Locals and class attributes are not module exports; recording them
    would bury the real API in noise."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text(
        "TOP = 1\n"
        "TYPED: int = 2\n"
        "def f():\n    local_only = 3\n    return local_only\n"
        "class C:\n    class_attr = 4\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    names = {c["name"] for c in next(m for m in modules if m["path"] == "m.py")["symbols"]["constants"]}
    assert names == {"TOP", "TYPED"}


def test_build_module_graph_constants_skip_non_identifier_targets(tmp_path):
    """Tuple unpacking and attribute/subscript targets have no single name a
    reader could look up, so they are deliberately not recorded."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text("import os\nKEEP = 1\na, b = 2, 3\nos.environ['X'] = '1'\n")
    modules, _graph, _unparseable = build_module_graph(repo)
    names = {c["name"] for c in next(m for m in modules if m["path"] == "m.py")["symbols"]["constants"]}
    assert names == {"KEEP"}


def test_build_module_graph_constants_key_present_for_non_python(tmp_path):
    """Only the Python extractor records bindings so far; every other language
    must still emit the key so consumers can read it unconditionally."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.js").write_text("export function f() { return 1; }\n")
    modules, _graph, _unparseable = build_module_graph(repo)
    assert next(m for m in modules if m["path"] == "a.js")["symbols"]["constants"] == []


def test_build_module_graph_javascript_commonjs_require_is_an_edge(tmp_path):
    """Handling only ESM `import` left every CommonJS codebase with an empty
    dependency graph: expressjs/express scanned as 141 modules with 0 resolved
    imports, so community detection emitted one cluster per file."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.js").write_text("function helper() { return 1; }\nmodule.exports = { helper };\n")
    (repo / "main.js").write_text("const { helper } = require('./mod');\nfunction run() { return helper(); }\n")

    _modules, dependency_graph, _unparseable = build_module_graph(repo)
    assert ("main.js", "mod.js") in {tuple(e) for e in dependency_graph["edges"]}


def test_build_module_graph_javascript_assigned_function_expressions_are_symbols(tmp_path):
    """Express defines its whole surface as `app.use = function use(fn) {...}`.
    Counting only `function f(){}` left 103 of its 141 files with no symbols at
    all, so the search index had nothing but a fallback chunk to embed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.js").write_text(
        "const app = {};\n"
        "app.use = function use(fn) { return fn; };\n"
        "app.route = (path) => path;\n"
        "exports.init = function init() {};\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    names = symbol_names(modules[0]["symbols"]["functions"])
    assert {"use", "route", "init"} <= set(names)


def test_build_module_graph_typescript_extracts_interfaces_and_type_aliases(tmp_path):
    """colinhacks/zod has 972 `export type`/`export interface` declarations in
    its core src - extracting only function/class declarations left 39 files
    with zero other symbols and 210 of these invisible to the index."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "types.ts").write_text(
        "export interface Foo {\n  bar(): void;\n}\n\n"
        "export type Baz = { x: number };\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    names = symbol_names(modules[0]["symbols"]["classes"])
    assert {"Foo", "Baz"} <= set(names)


def test_build_module_graph_typescript_extracts_types_nested_in_a_namespace(tmp_path):
    """zod nests types inside `export namespace EnumUtil { ... }` -
    enumUtil.ts is entirely declarations like this and produced no symbols
    at all before this, since only top-level shapes were ever checked."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "enumUtil.ts").write_text(
        "export namespace EnumUtil {\n"
        "  export type Values<T> = T[keyof T];\n"
        "  export interface Inner {\n"
        "    y: string;\n"
        "  }\n"
        "}\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    names = symbol_names(modules[0]["symbols"]["classes"])
    assert {"Values", "Inner"} <= set(names)


def test_build_module_graph_constants_extracted_for_every_language(tmp_path):
    """A file can export a public API with no function or class - Flask's
    signals.py is ten assignments. That shape exists in every language, and
    only Python was recording it."""
    cases = {
        "a.js": ("javascript", "export const API_KEY = 'x';\n", "API_KEY"),
        "a.ts": ("typescript", "export const API_KEY: string = 'x';\n", "API_KEY"),
        "a.go": ("go", "package a\n\nconst MaxRetries = 3\n", "MaxRetries"),
        "a.rs": ("rust", "pub const MAX_RETRIES: i32 = 3;\n", "MAX_RETRIES"),
        "a.rb": ("ruby", "MAX_RETRIES = 3\n", "MAX_RETRIES"),
        "a.c": ("c", "#define MAX_RETRIES 3\n", "MAX_RETRIES"),
    }
    for filename, (_lang, body, expected) in cases.items():
        repo = tmp_path / filename.replace(".", "_")
        repo.mkdir()
        (repo / filename).write_text(body)
        modules, _graph, _unparseable = build_module_graph(repo)
        found = symbol_names(modules[0]["symbols"]["constants"])
        assert expected in found, f"{filename}: expected {expected}, got {found}"


def test_build_module_graph_has_modifier_does_not_false_positive_on_substring(tmp_path):
    """has_modifier used to check `w in head` (plain substring), so a
    declaration whose identifier merely contained a modifier word - e.g.
    "construct_id" containing "const" - was misclassified as a constant.
    An ordinary, non-const/non-static declaration with such a name must not
    be extracted."""
    cases = {
        "a.c": ("c", "int construct_id = 5;\n"),
        "a.java": ("java", "package a;\npublic class A { Object constants_registry = null; }\n"),
    }
    for filename, (_lang, body) in cases.items():
        repo = tmp_path / filename.replace(".", "_")
        repo.mkdir()
        (repo / filename).write_text(body)
        modules, _graph, _unparseable = build_module_graph(repo)
        found = symbol_names(modules[0]["symbols"]["constants"])
        assert found == [], f"{filename}: expected no constants, got {found}"


def test_build_module_graph_ruby_extracts_constants_declared_inside_class_or_module(tmp_path):
    """Ruby constants are idiomatically declared inside a module or class
    body, not at file scope - a real repo scan (sinatra/sinatra) found 10
    constants indented inside module/class bodies and 0 at true top level.
    Sinatra::Base::DROP_BODY_RESPONSES is exactly the API surface this
    feature exists to capture."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "base.rb").write_text(
        "module Sinatra\n"
        "  class Base\n"
        "    DROP_BODY = [204].freeze\n"
        "  end\n"
        "end\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    assert symbol_names(modules[0]["symbols"]["constants"]) == ["DROP_BODY"]


def test_build_module_graph_ruby_extracts_constants_nested_inside_conditional_and_exception_blocks(tmp_path):
    """Real bug: a constant gated on a RUBY_VERSION/platform check, or
    wrapped in begin/rescue for a defensive fallback, is exactly as
    idiomatic a class-body constant as the flat case above - but its
    immediate parent is "then"/"begin"/"rescue", never "body_statement"
    directly, so the flat in-body check alone left it silently invisible.
    A constant nested the same way inside a def's body must still stay
    excluded."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "base.rb").write_text(
        "module Sinatra\n"
        "  class Base\n"
        "    if RUBY_VERSION >= \"3.0\"\n"
        "      BAR = 1\n"
        "    end\n"
        "    begin\n"
        "      BAZ = 2\n"
        "    rescue\n"
        "      QUX = 3\n"
        "    end\n"
        "    def method_local\n"
        "      if true\n"
        "        LOCAL = 4\n"
        "      end\n"
        "    end\n"
        "  end\n"
        "end\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    assert sorted(symbol_names(modules[0]["symbols"]["constants"])) == ["BAR", "BAZ", "QUX"]


def test_build_module_graph_ruby_does_not_extract_a_constant_assigned_inside_a_method(tmp_path):
    """A capitalised assignment inside a def body is a method-local, not
    part of the type's public API - must stay excluded even though it sits
    inside a class body the same as a real constant does."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "base.rb").write_text(
        "module Sinatra\n"
        "  class Base\n"
        "    def foo\n"
        "      CONST = 1\n"
        "    end\n"
        "  end\n"
        "end\n"
    )
    modules, _graph, _unparseable = build_module_graph(repo)
    assert symbol_names(modules[0]["symbols"]["constants"]) == []


def test_build_module_graph_constants_key_always_present(tmp_path):
    """Consumers read symbols["constants"] unconditionally, so it must exist
    even for a language whose extractor records none."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.java").write_text("package a;\npublic class A { void f() {} }\n")
    modules, _graph, _unparseable = build_module_graph(repo)
    assert "constants" in modules[0]["symbols"]


def _java_symbols(repo: Path):
    """{name: entry} across functions and classes for the single Java module."""
    modules, _graph, _unparseable = build_module_graph(repo)
    module = next(m for m in modules if m["path"].endswith(".java"))
    symbols = module["symbols"]
    return {s["name"]: s for s in symbols["functions"] + symbols["classes"]}


def test_build_module_graph_java_visibility_reads_java_modifiers(tmp_path):
    """is_public was `not _is_nested_in_function(node)` - a fair proxy for
    Python, which has no access modifiers, but wrong for Java.
    docs_reference filters the generated API reference on this flag, so
    private methods were being published as public API."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Excluder.java").write_text(
        "package com.example;\n"
        "public final class Excluder {\n"
        "  public void shown() { }\n"
        "  private void hidden() { }\n"
        "  protected void alsoHidden() { }\n"
        "}\n"
    )

    symbols = _java_symbols(repo)

    assert symbols["shown"]["is_public"] is True
    assert symbols["hidden"]["is_public"] is False
    assert symbols["alsoHidden"]["is_public"] is False


def test_build_module_graph_java_interface_members_are_implicitly_public(tmp_path):
    """The absent-modifier case, and the reason this is not just "look for the
    public keyword": a member of an interface or annotation type carries no
    `modifiers` node at all and is public by Java's own rules. Treating that as
    private would hide google/gson's TypeAdapterFactory.create - a worse error
    than the one being fixed."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "TypeAdapterFactory.java").write_text(
        "package com.example;\n"
        "public interface TypeAdapterFactory {\n"
        "  TypeAdapter create(Gson gson, TypeToken type);\n"
        "}\n"
    )

    symbols = _java_symbols(repo)

    assert symbols["create"]["is_public"] is True


def test_build_module_graph_java_interface_symbol_is_pure_declaration_but_class_is_not(tmp_path):
    """AutoMapper's Mapper.cs shape: a file pairs a small interface with the
    real concrete implementation. The file-level is_declaration_only check no
    longer flags this file at all (see test_search_index.py), but the
    interface's own chunk should still carry the demotion on its own terms -
    is_pure_declaration is how build_chunks does that per-symbol instead of
    per-file."""
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Mapper.java").write_text(
        "package com.example;\n"
        "public interface IMapper {\n"
        "  Object map();\n"
        "}\n"
        "public class Mapper implements IMapper {\n"
        "  public Object map() { return doMap(); }\n"
        "  private Object doMap() { return null; }\n"
        "}\n"
    )

    symbols = _java_symbols(repo)

    assert symbols["IMapper"].get("is_pure_declaration", False) is True
    assert symbols["Mapper"].get("is_pure_declaration", False) is False


def test_build_module_graph_java_package_private_class_is_not_public(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Internal.java").write_text(
        "package com.example;\nclass Internal {\n  void helper() { }\n}\n"
    )

    symbols = _java_symbols(repo)

    assert symbols["Internal"]["is_public"] is False


def test_python_from_import_of_exported_class_does_not_match_module_by_case(tmp_path, monkeypatch):
    # sympy: `from sympy.physics.vector import Point` where Point is a class
    # exported by vector/__init__.py and the real module is vector/point.py.
    # On a case-insensitive filesystem (macOS) Path.exists() for
    # vector/Point.py is True, so the name was wrongly treated as a submodule.
    repo = tmp_path / "repo"
    vector = repo / "pkg" / "vector"
    vector.mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("")
    (vector / "__init__.py").write_text("from .point import Point\n")
    (vector / "point.py").write_text("class Point:\n    pass\n")
    (repo / "pkg" / "body.py").write_text("from pkg.vector import Point\n")

    # Simulate a case-insensitive filesystem on any host.
    real_exists = Path.exists

    def insensitive_exists(self, *args, **kwargs):
        if real_exists(self, *args, **kwargs):
            return True
        parent = self.parent
        if not real_exists(parent):
            return False
        return any(child.name.lower() == self.name.lower() for child in parent.iterdir())

    monkeypatch.setattr(Path, "exists", insensitive_exists)

    modules, _graph, _unparseable = build_module_graph(repo)
    by_path = {m["path"]: m for m in modules}

    assert by_path["pkg/body.py"]["imports"] == ["pkg/vector/__init__.py"]
    assert "pkg/body.py" in by_path["pkg/vector/__init__.py"]["imported_by"]
    assert by_path["pkg/vector/point.py"]["imported_by"] == ["pkg/vector/__init__.py"]


def test_exact_case_check_lists_each_directory_once_and_sees_new_files(tmp_path, monkeypatch):
    import os

    import aletheore.scanner.graph as graph

    repo = tmp_path / "repo"
    pkg = repo / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "a.py").write_text("")
    (pkg / "b.py").write_text("")

    listed = []
    real_listdir = os.listdir
    monkeypatch.setattr(graph.os, "listdir", lambda d: listed.append(str(d)) or real_listdir(d))
    graph._listing_at.cache_clear()

    assert graph._exists_exact_case(repo, pkg / "a.py")
    assert graph._exists_exact_case(repo, pkg / "b.py")
    assert listed.count(str(pkg)) == 1  # second lookup in the same directory reuses the listing

    (pkg / "c.py").write_text("")
    os.utime(pkg, ns=(0, pkg.stat().st_mtime_ns + 1_000_000_000))  # a coarse filesystem clock must not hide the add
    assert graph._exists_exact_case(repo, pkg / "c.py")


def test_exact_case_check_falls_back_to_a_live_listing_when_the_cache_key_did_not_change(tmp_path, monkeypatch):
    # Flash Review catch: _listing_at is keyed on the directory's mtime, assuming mtime always bumps on
    # an add. On a coarse-granularity filesystem it sometimes doesn't within the same tick - simulated
    # here by forcing stat() to keep reporting the pre-add mtime even after a new file lands, so the
    # lru_cache would reuse the stale listing without the live os.listdir fallback this test covers.
    import aletheore.scanner.graph as graph

    repo = tmp_path / "repo"
    pkg = repo / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "a.py").write_text("")

    graph._listing_at.cache_clear()
    assert graph._exists_exact_case(repo, pkg / "a.py")  # primes the cache keyed on pkg's current mtime
    stale_mtime_ns = pkg.stat().st_mtime_ns

    (pkg / "c.py").write_text("")
    real_stat = Path.stat

    class _FrozenClockStat:
        def __init__(self, real_result):
            self._real = real_result

        def __getattr__(self, name):
            return getattr(self._real, name)

        @property
        def st_mtime_ns(self):
            return stale_mtime_ns

    def frozen_clock_stat(self, *args, **kwargs):
        result = real_stat(self, *args, **kwargs)
        return _FrozenClockStat(result) if self == pkg else result

    monkeypatch.setattr(Path, "stat", frozen_clock_stat)

    assert graph._exists_exact_case(repo, pkg / "c.py")


def test_exact_case_check_verifies_discovered_components_of_a_candidate_beside_the_repo(tmp_path):
    import aletheore.scanner.graph as graph

    repo = tmp_path / "repo"
    repo.mkdir()
    sibling = tmp_path / "shared" / "lib"
    sibling.mkdir(parents=True)
    (sibling / "mod.py").write_text("")

    assert graph._exists_exact_case(repo, sibling / "mod.py")
    # same file, wrong-cased directory component: where the filesystem ignores case exists() is True, and the
    # check must still reject it because the on-disk spelling is "shared".
    wrong = tmp_path / "Shared" / "lib" / "mod.py"
    assert not graph._exists_exact_case(repo, wrong)

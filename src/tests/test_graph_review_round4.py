"""Review follow-ups: cache fingerprints that cover config files and Go siblings, Rust include!/glob edge cases,
Java wildcard shadowing, Go paths given relative to the repo."""
import copy
from pathlib import Path

from aletheore.scanner import go_resolve, rust_resolve
from aletheore.scanner.graph import build_module_graph


def _write(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _edges(modules) -> dict[str, list[str]]:
    return {m["path"]: sorted(m["imports"]) for m in modules}


def _first_scan(repo: Path):
    sigs: dict[str, str] = {}
    modules, _g, _u = build_module_graph(repo, signatures_out=sigs)
    return modules, sigs


def _incremental(repo: Path, previous_modules, previous_sigs, changed: set[str]):
    cache = {m["path"]: copy.deepcopy(m) for m in previous_modules if m["path"] not in changed}
    go_resolve.clear_cache()
    modules, _g, _u = build_module_graph(repo, unchanged_modules=cache, prior_signatures=previous_sigs, signatures_out={})
    return modules


def test_go_cached_file_goes_stale_when_a_sibling_moves_a_declaration(tmp_path):
    _write(tmp_path, "p/a.go", "package p\n\nfunc Run() { Helper() }\n")
    _write(tmp_path, "p/b.go", "package p\n\nfunc Helper() {}\n")
    first, sigs = _first_scan(tmp_path)
    assert _edges(first)["p/a.go"] == ["p/b.go"]
    _write(tmp_path, "p/b.go", "package p\n\nfunc Other() {}\n")
    _write(tmp_path, "p/c.go", "package p\n\nfunc Helper() {}\n")
    go_resolve.clear_cache()
    clean, _ = _first_scan(tmp_path)
    assert _edges(clean)["p/a.go"] == ["p/c.go"]
    assert _edges(_incremental(tmp_path, first, sigs, {"p/b.go", "p/c.go"})) == _edges(clean)


def test_go_body_only_sibling_edit_keeps_cached_modules(tmp_path):
    _write(tmp_path, "p/a.go", "package p\n\nfunc Run() { Helper() }\n")
    _write(tmp_path, "p/b.go", "package p\n\nfunc Helper() {}\n")
    first, sigs = _first_scan(tmp_path)
    _write(tmp_path, "p/b.go", "package p\n\nfunc Helper() { _ = 1 }\n")
    go_resolve.clear_cache()
    cache = {m["path"]: m for m in first if m["path"] != "p/b.go"}
    modules, _g, _u = build_module_graph(tmp_path, unchanged_modules=cache, prior_signatures=sigs)
    assert any(m is cache["p/a.go"] for m in modules)


def test_ts_cached_module_goes_stale_when_tsconfig_gains_paths(tmp_path):
    _write(tmp_path, "src/a.ts", 'import { x } from "@/util";\nexport const y = x;\n')
    _write(tmp_path, "src/util.ts", "export const x = 1;\n")
    first, sigs = _first_scan(tmp_path)
    assert _edges(first)["src/a.ts"] == []
    _write(tmp_path, "tsconfig.json", '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}}')
    clean, _ = _first_scan(tmp_path)
    assert _edges(clean)["src/a.ts"] == ["src/util.ts"]
    assert _edges(_incremental(tmp_path, first, sigs, set())) == _edges(clean)


def test_go_same_package_targets_with_a_relative_repo_path(tmp_path, monkeypatch):
    _write(tmp_path, "p/a.go", "package p\n\nfunc Run() { Helper() }\n")
    _write(tmp_path, "p/b.go", "package p\n\nfunc Helper() {}\n")
    monkeypatch.chdir(tmp_path)
    go_resolve.clear_cache()
    assert go_resolve.same_package_targets(Path("."), tmp_path / "p" / "a.go") == ["p/b.go"]


def test_go_member_lookup_indexes_large_peer_tables_without_losing_edges(tmp_path):
    methods = [f"Lookup{i:02d}" for i in range(32)]
    _write(
        tmp_path,
        "p/use.go",
        "package p\n\ntype Widget struct{}\n\nfunc Use(w Widget) {\n"
        + "".join(f"\tw.{name}()\n" for name in methods)
        + "}\n",
    )
    _write(tmp_path, "p/widget.go", "package p\n\ntype Widget struct{}\n")
    for index, name in enumerate(methods):
        _write(tmp_path, f"p/method_{index:02d}.go", f"package p\n\nfunc (Widget) {name}() {{}}\n")

    go_resolve.clear_cache()
    modules, _graph, _usages = build_module_graph(tmp_path)

    assert set(_edges(modules)["p/use.go"]) == {
        f"p/method_{index:02d}.go" for index in range(len(methods))
    }


def test_go_package_table_is_parsed_once_for_many_call_site_lookups(tmp_path, monkeypatch):
    """R18 regression: a call-site lookup must reuse the package-wide index.

    The old path reparsed every sibling file for each call site. The fixture
    makes each consumer use a package-level function, then asks for its
    dependencies repeatedly. Counting the parser entry point proves that the
    table is built once, rather than relying on a noisy wall-clock threshold.
    """
    file_count = 48
    for index in range(file_count):
        _write(
            tmp_path,
            f"p/use_{index:02d}.go",
            f"package p\n\nfunc Use{index:02d}() {{ Helper{index:02d}() }}\n",
        )
        _write(
            tmp_path,
            f"p/helper_{index:02d}.go",
            f"package p\n\nfunc Helper{index:02d}() {{}}\n",
        )

    calls = 0
    original_analyse_file = go_resolve.analyse_file

    def count_analyse_file(source):
        nonlocal calls
        calls += 1
        return original_analyse_file(source)

    go_resolve.clear_cache()
    monkeypatch.setattr(go_resolve, "analyse_file", count_analyse_file)
    try:
        for index in range(file_count):
            path = tmp_path / "p" / f"use_{index:02d}.go"
            assert go_resolve.same_package_targets(tmp_path, path) == [
                f"p/helper_{index:02d}.go"
            ]
            # Repeated call sites in one file must also hit the cached table.
            assert go_resolve.same_package_targets(tmp_path, path) == [
                f"p/helper_{index:02d}.go"
            ]
        assert calls == file_count * 2
    finally:
        go_resolve.clear_cache()


def test_rust_include_in_a_block_comment_is_not_an_import(tmp_path):
    _write(tmp_path, "Cargo.toml", '[package]\nname = "c"\nversion = "0.1.0"\n')
    _write(tmp_path, "src/gen.rs", "pub fn g() {}\n")
    live = 'include!("gen.rs");\n'
    assert rust_resolve.extra_imports(tmp_path, tmp_path / "src/lib.rs", live) == ["@path:gen.rs"]
    assert rust_resolve.extra_imports(tmp_path, tmp_path / "src/lib.rs", f"/* {live} */\n// {live}") == []


def test_rust_bare_glob_keeps_nothing_without_a_prefix():
    assert rust_resolve.flatten_use("*", keep_glob=True) == []
    assert rust_resolve.flatten_use("a::*", keep_glob=True) == ["a::*"]
    assert rust_resolve.flatten_use("a::{*, b}", keep_glob=True) == ["a::*", "a::b"]


def test_git_quoted_paths_are_unquoted():
    from aletheore.scanner.cache_scope import languages_to_reextract, parse_name_status

    changes = parse_name_status('A\t"src/\\316\\261.go"\nM\tplain.py\nA\t"tab\\there.rs"\n')
    assert changes == [("A", "src/α.go"), ("M", "plain.py"), ("A", "tab\there.rs")]
    assert languages_to_reextract(changes[:1]) == frozenset({"go"})


def test_rust_macro_arm_with_a_trailing_separator_and_an_inline_invocation(tmp_path):
    _write(tmp_path, "Cargo.toml", '[package]\nname = "c"\nversion = "0.1.0"\n')
    _write(tmp_path, "src/lib.rs", "macro_rules! mods { ($a:ident, $b:ident,) => { mod $a; mod $b; }; }\n")
    rust_resolve.clear_cache()
    src = "let _x = mods!(alpha, beta,);\n"
    assert rust_resolve.extra_imports(tmp_path, tmp_path / "src/lib.rs", src) == ["self::alpha", "self::beta"]


def test_go_members_off_skips_the_member_analysis(tmp_path, monkeypatch):
    _write(tmp_path, "p/a.go", "package p\n\ntype T struct{}\n\nfunc (t T) Run() {}\n")
    monkeypatch.setenv("ALETHEORE_GO_MEMBERS", "off")
    go_resolve.clear_cache()
    info = go_resolve._package_files(str(tmp_path / "p"))["a.go"]
    assert info[5] == (frozenset(),) * 9
    monkeypatch.delenv("ALETHEORE_GO_MEMBERS")
    go_resolve.clear_cache()
    assert go_resolve._package_files(str(tmp_path / "p"))["a.go"][5] != (frozenset(),) * 9


def test_java_own_declaration_shadows_a_wildcard_import(tmp_path):
    _write(tmp_path, "src/a/Foo.java", "package a;\npublic class Foo {}\n")
    _write(tmp_path, "src/b/Use.java", "package b;\nimport a.*;\npublic class Use { Foo f; }\nclass Foo {}\n")
    _write(tmp_path, "src/d/Plain.java", "package d;\nimport a.*;\npublic class Plain { Foo f; }\n")
    edges = _edges(build_module_graph(tmp_path)[0])
    assert edges["src/b/Use.java"] == []
    assert edges["src/d/Plain.java"] == ["src/a/Foo.java"]

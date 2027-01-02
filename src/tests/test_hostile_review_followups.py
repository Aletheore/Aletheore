import os
import stat
import subprocess

import pytest

from aletheore import secrets
from aletheore.config_suppression import describe_suppressions
from aletheore.static_analysis import language_tools


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_suppression_share_handles_a_very_deep_tree(tmp_path):
    current = tmp_path
    for _ in range(1050):
        current = current / "d"
        try:
            current.mkdir()
        except OSError:
            break  # the platform's path limit
    _write(tmp_path / "app.py", "x = 1\n")
    result = describe_suppressions(tmp_path, {"ignored_paths": ["app.py"]})
    assert result["ignored_source_files"] == 1


def test_suppression_share_ignores_files_the_scanner_never_reads(tmp_path):
    _write(tmp_path / "app.py", "x = 1\n")
    for index in range(4):
        _write(tmp_path / "node_modules" / f"{index}.js", "x\n")
    result = describe_suppressions(tmp_path, {"ignored_paths": ["app.py"]})
    assert result["ignored_share"] == 1.0 and result["warnings"]


def test_include_split_by_a_comment_is_still_a_hazard(tmp_path):
    source = _write(tmp_path / "m.c", '#/**/include "/etc/passwd"\n')
    assert language_tools._outside_include_hazards("c", source, tmp_path)
    rust = _write(tmp_path / "lib.rs", 'const X: &str = include_str /**/ !("/etc/passwd");\n')
    assert language_tools._outside_include_hazards("rust", rust, tmp_path)


def test_parent_relative_include_inside_the_repo_is_allowed(tmp_path):
    repo = tmp_path.resolve()
    _write(repo / "include" / "api.h", "int f(void);\n")
    source = _write(repo / "src" / "main.c", '#include "../include/api.h"\n')
    assert language_tools._outside_include_hazards("c", source, repo) == []
    rust = _write(repo / "src" / "lib.rs", 'const X: &str = include_str!("../include/api.h");\n')
    assert language_tools._outside_include_hazards("rust", rust, repo) == []


def test_a_source_that_includes_a_hazardous_header_is_not_compiled(tmp_path):
    repo = tmp_path.resolve()
    header = _write(repo / "b.inc", '#include "/etc/passwd"\n')
    _write(repo / "a.h", f'#include "{header.name}"\n')
    main = _write(repo / "main.c", '#include "a.h"\n')
    clean = _write(repo / "clean.c", "int x;\n")
    inventory = {"c": [main, clean]}
    findings = language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["c"] == [clean]
    assert [f["path"] for f in findings] == ["main.c"]


def test_one_hazardous_rust_file_stops_compiling_the_crate(tmp_path):
    repo = tmp_path.resolve()
    root = _write(repo / "lib.rs", "mod evil;\n")
    evil = _write(repo / "evil.rs", 'const X: &str = include_str!("/etc/passwd");\n')
    inventory = {"rust": [evil, root]}
    language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_newly_accepted_secret_is_reported_when_the_count_is_unchanged():
    from aletheore.history import _newly_accepted_warnings

    def finding(name, accepted):
        return {"path": name, "line": 1, "pattern": "p", "match_preview": name, "accepted": accepted}

    old = [finding("a", True), finding("b", False)]
    new = [finding("a", False), finding("b", True)]
    assert _newly_accepted_warnings(old, new) == [".aletheore.json now accepts a secret finding: b (p)"]
    assert _newly_accepted_warnings(old, old) == []


def test_csharp_ancestry_of_a_very_long_chain():
    from aletheore.scanner.graph import _transitive_bases

    chain = {f"C{i}": {f"C{i + 1}"} for i in range(3000)}
    assert len(_transitive_bases("C0", chain)) == 3000
    assert _transitive_bases("A", {"A": {"B"}, "B": {"A"}}) == {"A", "B"}


def test_rust_include_chain_through_a_non_source_file_is_checked(tmp_path):
    repo = tmp_path.resolve()
    _write(repo / "payload.inc", 'const X: &str = include_str!("/etc/passwd");\n')
    root = _write(repo / "src" / "lib.rs", 'include!("../payload.inc");\n')
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_include_chain_keeps_the_directory_the_compiler_sees_through_a_symlink(tmp_path):
    repo = (tmp_path / "repo").resolve()
    _write(repo / "real" / "h.h", '#include "../data.h"\n')
    _write(repo / "data.h", "int a;\n")
    _write(tmp_path / "data.h", "int outside;\n")
    (repo / "alias.h").symlink_to(repo / "real" / "h.h")
    main = _write(repo / "src" / "main.c", '#include "../alias.h"\n')
    inventory = {"c": [main]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["c"] == []


def test_include_cycle_terminates(tmp_path):
    repo = tmp_path.resolve()
    _write(repo / "a.h", '#include "b.h"\n')
    _write(repo / "b.h", '#include "a.h"\n')
    main = _write(repo / "main.c", '#include "a.h"\n')
    inventory = {"c": [main]}
    assert language_tools._drop_hazardous_sources(inventory, repo) == []


def test_acceptance_warning_survives_a_flood_of_other_warnings():
    from aletheore.history import _order_config_warnings

    noise = [f"unknown key {i}" for i in range(30)]
    assert _order_config_warnings(noise, ["accepted"])[0] == "accepted"


def test_swapping_ignored_patterns_changes_the_warning(tmp_path):
    _write(tmp_path / "safe.py", "x = 1\n")
    _write(tmp_path / "creds.py", "x = 1\n")
    first = describe_suppressions(tmp_path, {"ignored_paths": ["safe.py"]})["warnings"]
    second = describe_suppressions(tmp_path, {"ignored_paths": ["creds.py"]})["warnings"]
    assert first and second and first != second


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_tracked_build_output_with_odd_names_and_links(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    _write(repo / "dist" / "key.txt", 'KEY = "AKIAABCDEFGHIJKLMNOP"\n')
    _write(repo / "lib" / "x.txt", "x\n")
    _write(repo / "build" / "k.txt", "x\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-f", ".")
    # A tracked directory later replaced by a link out of the repository must not be followed.
    _write(tmp_path / "outside" / "k.txt", "x\n")
    (repo / "build" / "k.txt").unlink()
    (repo / "build").rmdir()
    (repo / "build").symlink_to(tmp_path / "outside")
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "empty-index"))
    extras = secrets._tracked_files_in_skipped_dirs(repo, [], set())
    assert [rel for _, rel in extras] == ["dist/key.txt"]


def test_undecodable_tracked_name_has_a_printable_path(monkeypatch, tmp_path):
    (tmp_path / ".git").mkdir()
    listed = subprocess.CompletedProcess([], 0, stdout=b"dist/bad_\xff.js\0dist/bad_\xff.js\0")
    monkeypatch.setattr(secrets.subprocess, "run", lambda *a, **k: listed)
    monkeypatch.setattr(secrets.os, "lstat", lambda path: os.stat_result((stat.S_IFREG, 0, 0, 0, 0, 0, 0, 0, 0, 0)))
    extras = secrets._tracked_files_in_skipped_dirs(tmp_path, [], set())
    assert len(extras) == 1
    extras[0][1].encode("utf-8")


def test_rust_module_in_an_excluded_directory_is_checked(tmp_path):
    repo = tmp_path.resolve()
    root = _write(repo / "lib.rs", "mod build;\n")
    _write(repo / "build" / "mod.rs", 'const X: &str = include_str!("/etc/passwd");\n')
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_cargo_build_output_alone_does_not_stop_rust_checks(tmp_path):
    repo = tmp_path.resolve()
    root = _write(repo / "lib.rs", "fn f() {}\n")
    _write(repo / "target" / "debug" / "gen.rs", 'include!("/abs/gen.rs");\n')
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo) == []
    assert inventory["rust"] == [root]


def test_a_pathological_ignore_pattern_does_not_abort_the_measurement(tmp_path):
    _write(tmp_path / "app.py", "x = 1\n")
    result = describe_suppressions(tmp_path, {"ignored_paths": ["*", "**/" * 600 + "missing"]})
    assert any("could not be measured" in warning for warning in result["warnings"])
    assert any("ignored_paths hides" in warning for warning in result["warnings"])


def test_a_self_linking_rust_file_is_a_finding_not_a_crash(tmp_path):
    repo = tmp_path.resolve()
    root = _write(repo / "lib.rs", "fn f() {}\n")
    (repo / "unused.rs").symlink_to(repo / "unused.rs")
    inventory = {"rust": [root]}
    language_tools._drop_hazardous_sources(inventory, repo)


def test_unrelated_directory_link_does_not_stop_rust_checks(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "fn f() {}\n")
    try:
        (repo / "docs").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo) == []
    assert inventory["rust"] == [root]


def test_rust_module_reaching_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod foo;\n")
    _write(repo / "src" / "foo.rs", "pub mod bar;\n")
    try:
        (repo / "src" / "foo" / "bar").parent.mkdir(parents=True, exist_ok=True)
        (repo / "src" / "foo" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    findings = language_tools._drop_hazardous_sources(inventory, repo)
    assert findings
    assert "directory link leaves the repository" in findings[0]["message"]
    assert inventory["rust"] == []


def test_rust_macro_generated_mod_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(
        repo / "src" / "lib.rs",
        "macro_rules! load { ($name:ident) => { mod $name; } }\nload!(bar);\n",
    )
    try:
        (repo / "src" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_nested_lib_rs_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod foo;\n")
    _write(repo / "src" / "foo.rs", "mod lib;\n")
    _write(repo / "src" / "foo" / "lib.rs", "mod bar;\n")
    try:
        (repo / "src" / "foo" / "lib").mkdir(parents=True, exist_ok=True)
        (repo / "src" / "foo" / "lib" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_inline_mod_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod outer { mod inner; }\n")
    try:
        (repo / "src" / "outer").mkdir(parents=True, exist_ok=True)
        (repo / "src" / "outer" / "inner").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_included_file_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", 'include!("nested.inc");\n')
    _write(repo / "src" / "nested.inc", "mod bar;\n")
    try:
        (repo / "src" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_cfg_attr_path_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", '#[cfg_attr(all(), path = "\\x62ar/mod.rs")]\nmod foo;\n')
    try:
        (repo / "src" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_renamed_include_macro_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(
        repo / "src" / "lib.rs",
        'use std::include_str as read;\nconst S: &str = read!("\\x62ar/secret.txt");\n',
    )
    try:
        (repo / "src" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_plain_include_identifier_and_string_keep_inventory_with_unrelated_link(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    fn_file = _write(repo / "src" / "lib.rs", 'pub fn include() {}\npub const HELP: &str = "include";\n')
    try:
        (repo / "docs").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [fn_file]}
    assert language_tools._drop_hazardous_sources(inventory, repo) == []
    assert inventory["rust"] == [fn_file]


def test_rust_raw_path_attribute_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", '#[r#path = "\\x62ar/mod.rs"]\nmod foo;\n')
    try:
        (repo / "src" / "bar").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_nfc_equivalent_module_name_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod \u212a;\n")
    try:
        (repo / "src" / "K").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_case_insensitive_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod docs;\n")
    try:
        (repo / "src" / "Docs").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_combining_mark_module_name_with_directory_link_stops_crate(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", "mod a\u0305 { mod inner; }\n")
    try:
        (repo / "src" / "a\u0305").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo)
    assert inventory["rust"] == []


def test_rust_repeated_use_tokens_stay_linear_with_unrelated_link(tmp_path):
    repo = tmp_path.resolve() / "repo"
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    root = _write(repo / "src" / "lib.rs", f'pub const S: &str = "{"use " * 4000}";\n')
    try:
        (repo / "docs").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are unavailable")
    inventory = {"rust": [root]}
    assert language_tools._drop_hazardous_sources(inventory, repo) == []
    assert inventory["rust"] == [root]

from aletheore.config_suppression import describe_suppressions
from aletheore.static_analysis import language_tools


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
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

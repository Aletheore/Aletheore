from pathlib import Path

import pytest

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint_java import find_java_graph_sql_candidates


def _scan(tmp_path: Path, body: str):
    (tmp_path / "Controller.java").write_text(
        "class Controller { void handler(String fileName) throws Exception { " + body + " } }\n",
        encoding="utf-8",
    )
    return find_java_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["java"]),
        [{"file": "Controller.java", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )


@pytest.mark.parametrize("operation", [
    'java.nio.file.Files.createLink(java.nio.file.Path.of(fileName), java.nio.file.Path.of("/safe/target"));',
    'java.nio.file.Files.createLink(java.nio.file.Path.of("/safe/link"), java.nio.file.Path.of(fileName));',
    'java.nio.file.Files.createSymbolicLink(java.nio.file.Path.of(fileName), java.nio.file.Path.of("/safe/target"));',
    'java.nio.file.Files.createSymbolicLink(java.nio.file.Path.of("/safe/link"), java.nio.file.Path.of(fileName));',
    'new java.io.File("/safe/source").renameTo(new java.io.File(fileName));',
    'java.nio.file.Files.isSameFile(java.nio.file.Path.of(fileName), java.nio.file.Path.of("/safe/reference"));',
    'java.nio.file.Files.isSameFile(java.nio.file.Path.of("/safe/reference"), java.nio.file.Path.of(fileName));',
    'java.nio.file.Files.mismatch(java.nio.file.Path.of(fileName), java.nio.file.Path.of("/safe/reference"));',
    'java.nio.file.Files.mismatch(java.nio.file.Path.of("/safe/reference"), java.nio.file.Path.of(fileName));',
    'java.nio.file.Files.readAttributes(java.nio.file.Path.of(fileName), java.nio.file.attribute.BasicFileAttributes.class);',
    'java.nio.file.Files.walk(java.nio.file.Path.of(fileName));',
])
def test_java_multi_path_file_operations_include_all_tainted_paths(tmp_path, operation):
    findings, skipped = _scan(tmp_path, operation)
    assert skipped == []
    matches = [item for item in findings if item.get("cwe") == ["CWE-22"]]
    assert len(matches) == 1
    assert matches[0]["rule_id"] == "java-graph-route-path-traversal"


def test_java_file_rename_basename_remains_a_path_candidate(tmp_path):
    body = (
        'new java.io.File("/safe/source").renameTo('
        'new java.io.File(new java.io.File(fileName).getName()));'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert [item for item in findings if item.get("cwe") == ["CWE-22"]]

def test_java_normalized_resolve_with_throwing_containment_guard_is_safe(tmp_path):
    body = (
        'java.nio.file.Path root = java.nio.file.Path.of("/srv").toAbsolutePath().normalize(); '
        'java.nio.file.Path candidate = root.resolve(fileName).normalize(); '
        'if (!candidate.startsWith(root)) { throw new SecurityException(); } '
        'java.nio.file.Files.readString(candidate);'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_java_path_containment_does_not_trust_check_without_normalization(tmp_path):
    body = (
        'java.nio.file.Path root = java.nio.file.Path.of("/srv"); '
        'java.nio.file.Path candidate = root.resolve(fileName); '
        'if (!candidate.startsWith(root)) { throw new SecurityException(); } '
        'java.nio.file.Files.readString(candidate);'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_java_path_containment_does_not_trust_non_dominating_check(tmp_path):
    body = (
        'java.nio.file.Path root = java.nio.file.Path.of("/srv").toAbsolutePath().normalize(); '
        'java.nio.file.Path candidate = root.resolve(fileName).normalize(); '
        'if (candidate.startsWith(root)) { System.out.println("inside"); } '
        'java.nio.file.Files.readString(candidate);'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_java_path_containment_does_not_survive_overwrite(tmp_path):
    body = (
        'java.nio.file.Path root = java.nio.file.Path.of("/srv").toAbsolutePath().normalize(); '
        'java.nio.file.Path candidate = root.resolve(fileName).normalize(); '
        'if (!candidate.startsWith(root)) { throw new SecurityException(); } '
        'candidate = root.resolve(fileName); '
        'java.nio.file.Files.readString(candidate);'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert [item for item in findings if item.get("cwe") == ["CWE-22"]]

def test_java_normalized_resolve_inside_checked_branch_is_safe(tmp_path):
    body = (
        'java.nio.file.Path root = java.nio.file.Path.of("/srv").toAbsolutePath().normalize(); '
        'java.nio.file.Path candidate = root.resolve(fileName).normalize(); '
        'if (candidate.startsWith(root)) { java.nio.file.Files.readString(candidate); } '
        'else { throw new SecurityException(); }'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]

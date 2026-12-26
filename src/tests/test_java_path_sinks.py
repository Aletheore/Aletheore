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


def test_java_file_rename_basename_control_stays_quiet(tmp_path):
    body = (
        'new java.io.File("/safe/source").renameTo('
        'new java.io.File(new java.io.File(fileName).getName()));'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert not [item for item in findings if item.get("cwe") == ["CWE-22"]]

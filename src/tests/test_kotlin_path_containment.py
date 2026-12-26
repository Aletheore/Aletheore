from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint_kotlin import find_kotlin_graph_sql_candidates


def _scan(tmp_path: Path, body: str):
    (tmp_path / "Controller.kt").write_text(
        "class Controller { fun handler(fileName: String) { " + body + " } }\\n",
        encoding="utf-8",
    )
    return find_kotlin_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["kotlin"]),
        [{"file": "Controller.kt", "handler": "Controller.handler", "path": "/files/{fileName}"}],
    )


def _path_findings(findings):
    return [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_kotlin_normalized_path_reject_guard_before_sink_is_safe(tmp_path):
    body = (
        'val root: java.nio.file.Path = java.nio.file.Paths.get("/srv"); '
        'val candidate: java.nio.file.Path = root.resolve(fileName).normalize(); '
        'if (!candidate.startsWith(root)) { throw SecurityException() }; '
        'java.nio.file.Files.readString(candidate)'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert _path_findings(findings) == []


def test_kotlin_normalized_path_sink_inside_checked_branch_is_safe(tmp_path):
    body = (
        'val root: java.nio.file.Path = java.nio.file.Paths.get("/srv"); '
        'val candidate: java.nio.file.Path = root.resolve(fileName).normalize(); '
        'if (candidate.startsWith(root)) { java.nio.file.Files.readString(candidate) } '
        'else { throw SecurityException() }'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert _path_findings(findings) == []


def test_kotlin_path_guard_without_normalization_keeps_finding(tmp_path):
    body = (
        'val root: java.nio.file.Path = java.nio.file.Paths.get("/srv"); '
        'val candidate: java.nio.file.Path = root.resolve(fileName); '
        'if (!candidate.startsWith(root)) { throw SecurityException() }; '
        'java.nio.file.Files.readString(candidate)'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1


def test_kotlin_non_dominating_path_guard_keeps_finding(tmp_path):
    body = (
        'val root: java.nio.file.Path = java.nio.file.Paths.get("/srv"); '
        'val candidate: java.nio.file.Path = root.resolve(fileName).normalize(); '
        'if (candidate.startsWith(root)) { println("inside") }; '
        'java.nio.file.Files.readString(candidate)'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1


def test_kotlin_path_guard_does_not_survive_candidate_overwrite(tmp_path):
    body = (
        'val root: java.nio.file.Path = java.nio.file.Paths.get("/srv"); '
        'var candidate: java.nio.file.Path = root.resolve(fileName).normalize(); '
        'if (!candidate.startsWith(root)) { throw SecurityException() }; '
        'candidate = root.resolve(fileName); '
        'java.nio.file.Files.readString(candidate)'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1

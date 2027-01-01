from pathlib import Path

from aletheore.call_edges import build_call_graph
from aletheore.static_analysis.graph_taint_rust import find_rust_graph_sql_candidates


def _scan(tmp_path: Path, body: str):
    (tmp_path / "Controller.rs").write_text(
        "async fn handler(file_name: String) { " + body + " }\n",
        encoding="utf-8",
    )
    return find_rust_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["rust"]),
        [{"file": "Controller.rs", "handler": "handler", "path": "/files/{file_name}"}],
    )


def _path_findings(findings):
    return [item for item in findings if item.get("cwe") == ["CWE-22"]]


def test_rust_canonicalized_path_with_rejecting_guard_is_safe(tmp_path):
    body = (
        'let root = std::fs::canonicalize("/srv").unwrap(); '
        'let candidate = root.join(file_name).canonicalize().unwrap(); '
        'if !candidate.starts_with(&root) { return; } '
        'std::fs::read_to_string(&candidate).unwrap();'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert _path_findings(findings) == []


def test_rust_canonicalized_path_inside_checked_branch_is_safe(tmp_path):
    body = (
        'let root = std::fs::canonicalize("/srv").unwrap(); '
        'let candidate = root.join(file_name).canonicalize().unwrap(); '
        'if candidate.starts_with(&root) { std::fs::read_to_string(&candidate).unwrap(); } '
        'else { return; }'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert _path_findings(findings) == []


def test_rust_path_guard_without_candidate_canonicalization_keeps_finding(tmp_path):
    body = (
        'let root = std::fs::canonicalize("/srv").unwrap(); '
        'let candidate = root.join(file_name); '
        'if !candidate.starts_with(&root) { return; } '
        'std::fs::read_to_string(&candidate).unwrap();'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1


def test_rust_non_dominating_path_guard_keeps_finding(tmp_path):
    body = (
        'let root = std::fs::canonicalize("/srv").unwrap(); '
        'let candidate = root.join(file_name).canonicalize().unwrap(); '
        'if candidate.starts_with(&root) { println!("inside"); } '
        'std::fs::read_to_string(&candidate).unwrap();'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1


def test_rust_path_guard_does_not_survive_candidate_overwrite(tmp_path):
    body = (
        'let root = std::fs::canonicalize("/srv").unwrap(); '
        'let mut candidate = root.join(file_name).canonicalize().unwrap(); '
        'if !candidate.starts_with(&root) { return; } '
        'candidate = root.join(file_name); '
        'std::fs::read_to_string(&candidate).unwrap();'
    )
    findings, skipped = _scan(tmp_path, body)
    assert skipped == []
    assert len(_path_findings(findings)) == 1


def test_rust_path_guard_does_not_trust_request_controlled_root(tmp_path):
    source = (
        'async fn handler(root_input: String, file_name: String) { '
        'let root = std::fs::canonicalize(root_input).unwrap(); '
        'let candidate = root.join(file_name).canonicalize().unwrap(); '
        'if !candidate.starts_with(&root) { return; } '
        'std::fs::read_to_string(&candidate).unwrap(); }\n'
    )
    (tmp_path / "Controller.rs").write_text(source, encoding="utf-8")
    findings, skipped = find_rust_graph_sql_candidates(
        tmp_path,
        build_call_graph(tmp_path, ["rust"]),
        [{"file": "Controller.rs", "handler": "handler", "path": "/files/{root_input}/{file_name}"}],
    )
    assert skipped == []
    assert len(_path_findings(findings)) == 1

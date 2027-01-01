from aletheore.static_analysis.swift_recursion_filter import filter_proven_swift_overload_recursion


def _finding(path, line):
    return {"check_id": "swift-unbounded-recursion", "path": str(path), "start": {"line": line, "col": 1}}


def test_swift_recursion_filter_drops_only_exact_overload_calls(tmp_path):
    source = """struct Sample {
    static func visit(_ value: Int) {
        visit(label: String(value))
    }
    static func visit(label: String) {}

    static func descend(_ depth: Int) {
        if depth > 0 { descend(depth - 1) }
    }
}
"""
    path = tmp_path / "Sample.swift"
    path.write_text(source, encoding="utf-8")
    overload = _finding(path, 2)
    recursive = _finding(path, 6)

    results = filter_proven_swift_overload_recursion([overload, recursive], tmp_path)

    assert results == [recursive]


def test_swift_recursion_filter_fails_open_without_exact_graph_edges(tmp_path, monkeypatch):
    source = "struct Sample { static func visit(_ value: Int) { visit(label: String(value)) } }\n"
    path = tmp_path / "Sample.swift"
    path.write_text(source, encoding="utf-8")
    finding = _finding(path, 1)

    monkeypatch.setattr(
        "aletheore.call_edges.build_call_graph",
        lambda *_args: type("Graph", (), {"failed_languages": [], "edges": set()})(),
    )

    assert filter_proven_swift_overload_recursion([finding], tmp_path) == [finding]

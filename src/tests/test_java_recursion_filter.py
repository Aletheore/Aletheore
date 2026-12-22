from aletheore.static_analysis.java_recursion_filter import filter_proven_java_overload_recursion


def _result(path, source, line, needle):
    text = source.splitlines()[line - 1]
    return {
        "check_id": "java-unbounded-recursion",
        "path": str(path),
        "start": {"line": line, "col": text.index(needle) + 1},
    }


def test_java_recursion_filter_drops_overload_and_finite_type_graph_walks(tmp_path):
    source = """class Sample {
    static int read() { return 0; }
    static int read(int[] values) {
        if (values.length > 0) return read();
        return 0;
    }
    static void guarded(Node node, java.util.Set<Node> visited) {
        if (node == null || !visited.add(node)) return;
        guarded(node.parent, visited);
    }
    static void typeWalk(Class<?> type, java.util.Set<Class<?>> visited) {
        if (!visited.add(type)) return;
        for (Class<?> iface : type.getInterfaces()) typeWalk(iface, visited);
    }
    static Node walk(Node node) {
        if (node == null) return null;
        return walk(node.parent);
    }
}
"""
    path = tmp_path / "Sample.java"
    path.write_text(source, encoding="utf-8")
    overload = _result(path, source, 4, "read()")
    guarded = _result(path, source, 9, "guarded(")
    type_walk = _result(path, source, 13, "typeWalk(")
    recursive = _result(path, source, 17, "walk(")

    results = filter_proven_java_overload_recursion([overload, guarded, type_walk, recursive], tmp_path)

    assert results == [guarded, recursive]


def test_java_recursion_filter_fails_open_when_graph_evidence_is_ambiguous(tmp_path, monkeypatch):
    source = "class Sample { static int read(int[] values) { return read(); } static int read() { return 0; } }\n"
    path = tmp_path / "Sample.java"
    path.write_text(source, encoding="utf-8")
    finding = _result(path, source, 1, "read()")

    # No resolved edge at this site means the Semgrep candidate is preserved.
    monkeypatch.setattr(
        "aletheore.call_edges.build_call_graph",
        lambda *_args: type("Graph", (), {"failed_languages": [], "edges": set()})(),
    )
    assert filter_proven_java_overload_recursion([finding], tmp_path) == [finding]

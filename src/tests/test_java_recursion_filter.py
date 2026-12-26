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


def test_java_recursion_filter_reads_the_guard_condition_and_return_exactly(tmp_path):
    source = """class Walk {
    static void hashSet(java.util.HashSet<Class<?>> seen, Class<?> type) {
        if (!seen.add(type)) return;
        hashSet(seen, type.getSuperclass());
    }
    static void rawSet(java.util.Set<Class> seen, Class type) {
        if (seen.add(type) && type != null) { rawSet(seen, type.getSuperclass()); }
    }
    static void eitherReturns(java.util.Set<Class<?>> seen, Class<?> type, boolean done) {
        if (!seen.add(type) || done) { return; }
        eitherReturns(seen, type.getSuperclass(), done);
    }
    static void forced(java.util.Set<Class<?>> seen, Class<?> type, boolean force) {
        if (seen.add(type) || force) { forced(seen, type.getSuperclass(), force); }
    }
    static void forcedReturn(java.util.Set<Class<?>> seen, Class<?> type, boolean force) {
        if (!seen.add(type) && force) return;
        forcedReturn(seen, type.getSuperclass(), force);
    }
    static void nestedReturn(java.util.Set<Class<?>> seen, Class<?> type, boolean debug) {
        if (!seen.add(type)) { if (debug) return; }
        nestedReturn(seen, type.getSuperclass(), debug);
    }
    static void wordReturn(java.util.Set<Class<?>> seen, Class<?> type) {
        if (!seen.add(type)) { System.out.println("return"); }
        wordReturn(seen, type.getSuperclass());
    }
}
"""
    path = tmp_path / "Walk.java"
    path.write_text(source, encoding="utf-8")
    hash_set = _result(path, source, 4, "hashSet(seen")
    raw_set = _result(path, source, 7, "rawSet(seen")
    either = _result(path, source, 11, "eitherReturns(seen")
    forced = _result(path, source, 14, "forced(seen")
    forced_return = _result(path, source, 18, "forcedReturn(seen")
    nested = _result(path, source, 22, "nestedReturn(seen")
    word = _result(path, source, 26, "wordReturn(seen")

    results = filter_proven_java_overload_recursion(
        [hash_set, raw_set, either, forced, forced_return, nested, word], tmp_path
    )

    # Guarded walks are dropped; a guard that `||`, `&&`, a nested `if` or a
    # string can bypass keeps the finding.
    assert results == [forced, forced_return, nested, word]

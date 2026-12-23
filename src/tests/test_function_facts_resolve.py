from aletheore.call_edges.model import CallEdge, CallGraph
from aletheore.function_facts.model import Call, FileFacts, FunctionFacts
from aletheore.function_facts.resolve import attach_callees


def _fn(file, name, calls):
    return FunctionFacts(file=file, qualified_name=name, start_line=1, end_line=9, signature=f"def {name}()", calls=tuple(calls))


def _files():
    return [
        FileFacts("a.py", "python", (_fn("a.py", "handler", [
            Call(5, "repo.save", "x", col=9),         # has an edge
            Call(6, "helper", "", col=4),             # defined in this repo, no edge: unresolved
            Call(7, "json.dumps", "x", col=9),        # not defined anywhere in the repo: external
        ]),)),
        FileFacts("b.py", "python", (_fn("b.py", "Repo.save", []), _fn("b.py", "helper", []))),
    ]


def _graph():
    g = CallGraph()
    g.add(CallEdge("a.py", "handler", 5, "b.py", "Repo.save", "resolved", callee_line=1, col=9))
    return g


def test_edge_matches_call_by_line_and_column():
    out = attach_callees(_files(), _graph())
    c = out[0].functions[0].calls[0]
    assert (c.resolved_file, c.resolved_name, c.confidence) == ("b.py", "Repo.save", "resolved")


def test_unmatched_internal_call_sets_unresolved_flag():
    f = attach_callees(_files(), _graph())[0].functions[0]
    assert f.calls[1].confidence == "unresolved" and f.calls[1].resolved_file is None
    assert "unresolved_calls" in f.flags


def test_external_call_is_not_flagged():
    f = attach_callees(_files(), _graph())[0].functions[0]
    assert f.calls[2].confidence == "external"
    only_external = FileFacts("c.py", "python", (_fn("c.py", "g", [Call(2, "json.dumps", "x", col=5)]),))
    assert "unresolved_calls" not in attach_callees([only_external] + _files()[1:], _graph())[0].functions[0].flags


def test_edge_matches_by_line_and_name_when_column_differs():
    files = [FileFacts("a.py", "python", (_fn("a.py", "handler", [Call(5, "repo.save", "x", col=0)]),)), _files()[1]]
    c = attach_callees(files, _graph())[0].functions[0].calls[0]
    assert c.resolved_name == "Repo.save"

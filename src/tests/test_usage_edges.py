from aletheore.usage_edges import ResolvedSite, definition_state, resolved_callers


def _graph(files, edges, languages=("python",), **extra):
    return {"checked": True, "version": 2, "languages": list(languages), "files": files, "edges": edges,
            "truncated": False, "stats": {}, **extra}


def test_edge_goes_to_the_definition_at_its_callee_line():
    # m.py defines a method get at line 2 and a function get at line 5; the edge targets line 5.
    graph = _graph(["m.py", "n.py"], [[1, "run", 10, 0, "get", 5, 0]])
    defs = [("m.py", "function", 2, 3), ("m.py", "function", 5, 6)]
    out = resolved_callers(graph, defs)
    assert out[("m.py", 5)] == [ResolvedSite("n.py", 10, "run", "resolved")]
    assert out[("m.py", 2)] == []


def test_recursive_edge_inside_own_range_is_dropped():
    graph = _graph(["a.py"], [[0, "fact", 4, 0, "fact", 1, 0]])
    out = resolved_callers(graph, [("a.py", "function", 1, 4)])
    assert out[("a.py", 1)] == []


def test_inferred_confidence_is_kept():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "f", 1, 1]])
    out = resolved_callers(graph, [("a.py", "function", 1, 2)])
    assert out[("a.py", 1)] == [ResolvedSite("b.py", 3, "run", "inferred")]


def test_callee_line_zero_falls_back_to_a_unique_name_in_the_file():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "Box.f", 0, 0]])
    out = resolved_callers(graph, [("a.py", "function", 7, 8)], name="f")
    assert out[("a.py", 7)] == [ResolvedSite("b.py", 3, "run", "resolved")]


def test_callee_line_zero_with_two_same_named_defs_is_not_guessed():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "f", 0, 0]])
    out = resolved_callers(graph, [("a.py", "function", 1, 2), ("a.py", "function", 5, 6)], name="f")
    assert out[("a.py", 1)] == [] and out[("a.py", 5)] == []


def test_a_truncated_graph_still_answers():
    # the resolved list may be incomplete, but the textual block covers the rest; the report says so (see test_usages_graph)
    assert definition_state(_graph(["a.py"], [], truncated=True), "a.py") == "ok"
    assert definition_state(_graph(["a.py"], []), "a.py") == "ok"


def test_state_unsupported_for_lua_and_skipped_without_graph():
    assert definition_state(_graph(["a.lua"], []), "a.lua") == "unsupported"
    assert definition_state({}, "a.py") == "skipped"


def test_callee_line_zero_for_a_different_name_is_not_attributed():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "other", 0, 0]])
    out = resolved_callers(graph, [("a.py", "function", 7, 8)], name="f")
    assert out[("a.py", 7)] == []


def test_annotated_definition_matches_the_edge_at_its_name_line():
    # Java/C#/Kotlin: start_line is the annotation line, the extractor's callee_line is the name line.
    graph = _graph(["A.java", "B.java"], [[1, "run", 9, 0, "A.bar", 4, 0]], languages=("java",))
    out = resolved_callers(graph, [("A.java", "function", 3, 6)], name="bar")
    assert out[("A.java", 3)] == [ResolvedSite("B.java", 9, "run", "resolved")]


def test_a_different_symbol_starting_on_the_same_line_is_not_attributed():
    # `class KC(val x: Int) { fun kk() = 1 }` on one line: the constructor edge targets KC, not kk.
    graph = _graph(["A.kt", "B.kt"], [[1, "mk", 5, 0, "KC", 1, 0]], languages=("kotlin",))
    out = resolved_callers(graph, [("A.kt", "function", 1, 1)], name="kk")
    assert out[("A.kt", 1)] == []


def test_constructor_edge_goes_to_the_class():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "Cache.__init__", 2, 0], [1, "run", 4, 0, "Other.__init__", 9, 0]])
    out = resolved_callers(graph, [("a.py", "class", 1, 5)], name="Cache")
    assert out[("a.py", 1)] == [ResolvedSite("b.py", 3, "run", "resolved")]


def test_innermost_same_named_definition_wins_when_ranges_nest():
    graph = _graph(["a.py", "b.py"], [[1, "run", 3, 0, "f", 4, 0]])
    out = resolved_callers(graph, [("a.py", "function", 1, 8), ("a.py", "function", 4, 6)], name="f")
    assert out[("a.py", 4)] == [ResolvedSite("b.py", 3, "run", "resolved")] and out[("a.py", 1)] == []


def test_language_present_but_with_zero_edges_is_no_edges():
    zero = _graph(["a.rs"], [], languages=("rust",))
    zero["stats"] = {"by_language": {"rust": {"call_sites": 0, "edges": 0, "external": 0, "unresolved": 0}}}
    assert definition_state(zero, "a.rs") == "no-edges"
    some = _graph(["a.rs"], [], languages=("rust",))
    some["stats"] = {"by_language": {"rust": {"call_sites": 4, "edges": 3, "external": 0, "unresolved": 1}}}
    assert definition_state(some, "a.rs") == "ok"


def test_definition_state_does_not_decode_the_edges():
    graph = _graph(["a.py"], ["not-an-edge-row"])
    assert definition_state(graph, "a.py") == "ok"

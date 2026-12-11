import time

from aletheore.change_impact import CallIndex, Seed, attach_quals, walk_callers


def _evidence(edges, *, truncated=False, checked=True, languages=("python",)):
    """edges: (caller_file, caller, call_line, callee_file, callee, callee_line[, "resolved" | "inferred"])"""
    if not checked:
        return {"repository": {"call_graph": {"checked": False, "reason": "skipped"}}}
    files: list[str] = []

    def fid(name):
        if name not in files:
            files.append(name)
        return files.index(name)

    rows = [[fid(e[0]), e[1], e[2], fid(e[3]), e[4], e[5], 1 if (len(e) > 6 and e[6] == "inferred") else 0] for e in edges]
    return {"repository": {"call_graph": {"checked": True, "version": 2, "languages": list(languages), "files": files,
                                          "edges": rows, "truncated": truncated, "stats": {}}}}


def _seed(file, symbol, qual=None, kind="symbol", lines=(1, 5)):
    return Seed(file, symbol, qual or symbol, kind, lines)


def _walk(edges, seeds, **kw):
    return walk_callers(CallIndex.from_evidence(_evidence(edges)), seeds, **kw)


def test_chain_reports_depths_call_sites_and_the_hop_each_came_through():
    edges = [("g.py", "b", 10, "f.py", "c", 1), ("h.py", "a", 20, "g.py", "b", 5)]

    result = _walk(edges, [_seed("f.py", "c")])

    assert [(c["file"], c["symbol"], c["depth"], c["call_site"], c["via"]) for c in result["callers"]] == [
        ("g.py", "b", 1, "g.py:10", "f.py:c"),
        ("h.py", "a", 2, "h.py:20", "g.py:b"),
    ]
    assert (result["total_found"], result["truncated"], result["depth_reached"]) == (2, False, 2)


def test_a_cycle_terminates_and_lists_each_symbol_once():
    edges = [("f.py", "a", 3, "f.py", "b", 8), ("f.py", "b", 9, "f.py", "a", 2)]

    result = _walk(edges, [_seed("f.py", "a")])

    assert [(c["symbol"], c["depth"]) for c in result["callers"]] == [("b", 1)]  # the seed is not listed as its own caller


def test_a_symbol_that_calls_itself_has_no_callers_listed():
    result = _walk([("f.py", "a", 3, "f.py", "a", 2)], [_seed("f.py", "a")])

    assert result["callers"] == [] and result["total_found"] == 0


def test_the_weakest_confidence_along_the_path_wins():
    edges = [("g.py", "b", 10, "f.py", "c", 1, "inferred"), ("h.py", "a", 20, "g.py", "b", 5, "resolved")]

    result = _walk(edges, [_seed("f.py", "c")])

    assert [(c["symbol"], c["confidence"]) for c in result["callers"]] == [("b", "inferred"), ("a", "inferred")]


def test_a_strong_path_to_the_same_caller_beats_a_weaker_one_found_first():
    edges = [("g.py", "b", 10, "f.py", "c", 1, "inferred"), ("g.py", "a", 3, "f.py", "c", 1, "resolved"),
             ("h.py", "x", 4, "g.py", "a", 2), ("h.py", "x", 5, "g.py", "b", 2)]

    result = _walk(edges, [_seed("f.py", "c")])

    assert {c["symbol"]: c["confidence"] for c in result["callers"]}["x"] == "resolved"


def test_the_depth_cap_stops_the_walk_and_says_so():
    edges = [(f"f{i + 1}.py", f"s{i + 1}", 1, f"f{i}.py", f"s{i}", 1) for i in range(5)]  # s5 -> s4 -> ... -> s0

    result = _walk(edges, [_seed("f0.py", "s0")], depth=3)

    assert [c["depth"] for c in result["callers"]] == [1, 2, 3]
    assert (result["depth_reached"], result["depth_capped"]) == (3, True)


def test_a_walk_that_ends_inside_the_depth_is_not_marked_capped():
    result = _walk([("g.py", "b", 1, "f.py", "c", 1)], [_seed("f.py", "c")], depth=3)

    assert result["depth_capped"] is False


def test_the_limit_caps_the_list_but_the_total_is_exact():
    edges = [(f"c{i:02d}.py", f"caller{i}", 1, "f.py", "hub", 1) for i in range(10)]

    result = _walk(edges, [_seed("f.py", "hub")], limit=4)

    assert len(result["callers"]) == 4 and result["total_found"] == 10 and result["truncated"] is True


def test_two_seeds_attribute_each_caller_to_the_nearest_seed():
    edges = [("x.py", "x", 1, "f.py", "s1", 1), ("y.py", "y", 1, "f.py", "s2", 1), ("x.py", "x", 2, "y.py", "y", 1)]

    result = _walk(edges, [_seed("f.py", "s1"), _seed("f.py", "s2")])

    by = {c["symbol"]: c for c in result["callers"]}
    assert (by["x"]["depth"], by["x"]["seed"]) == (1, "f.py:s1")
    assert by["y"]["seed"] == "f.py:s2"


def test_a_symbol_with_no_edges_gives_no_callers_and_no_error():
    result = _walk([("g.py", "b", 1, "f.py", "c", 1)], [_seed("f.py", "lonely")])

    assert result["callers"] == [] and result["total_found"] == 0 and result["available"] is True


def test_seeds_without_a_qualified_name_are_skipped():
    result = _walk([("g.py", "b", 1, "f.py", "c", 1)], [Seed("f.py", None, None, "file", None)])

    assert result["callers"] == []


def test_a_missing_call_graph_section_is_reported_unavailable_not_as_zero_callers():
    index = CallIndex.from_evidence(_evidence([], checked=False))

    result = walk_callers(index, [_seed("f.py", "c")])

    assert index.available is False and result["available"] is False and result["callers"] == []
    assert CallIndex.from_evidence({}).available is False


def test_the_index_reports_truncation_languages_and_callers():
    index = CallIndex.from_evidence(_evidence([("g.py", "b", 10, "f.py", "c", 1)], truncated=True, languages=("python", "go")))

    assert index.truncated is True and index.languages == ["python", "go"]
    assert index.callers_of("f.py", "c") == [{"caller_file": "g.py", "caller": "b", "line": 10, "confidence": "resolved"}]
    assert index.callers_of("f.py", "nobody") == []


def test_qual_at_matches_a_method_by_its_definition_line():
    index = CallIndex.from_evidence(_evidence([("g.py", "run", 3, "a.py", "Billing.apply", 20)]))

    assert index.qual_at("a.py", 20) == "Billing.apply"
    assert index.qual_at("a.py", 21) is None


def test_attach_quals_finds_a_decorated_function_whose_definition_line_is_inside_its_range():
    # the scanner's start_line is the decorator (10); the call graph's definition line is the `def` (11)
    evidence = _evidence([("g.py", "main", 3, "a.py", "run", 11), ("g.py", "main", 4, "a.py", "Billing.apply", 20)])
    index = CallIndex.from_evidence(evidence)
    seeds = [Seed("a.py", "run", None, "modified", (10, 15)), Seed("a.py", "apply", None, "symbol", (18, 25)),
             Seed("a.py", "unknown", None, "symbol", (40, 45)), Seed("a.py", None, None, "file", None)]

    quals = [s.qual for s in attach_quals(seeds, index)]

    assert quals == ["run", "Billing.apply", "unknown", None]  # a symbol with no edges falls back to its bare name


def test_ten_thousand_callers_stay_within_the_limit_and_run_fast():
    edges = [(f"c{i}.py", f"caller{i}", 1, "f.py", "hub", 1) for i in range(10_000)]
    index = CallIndex.from_evidence(_evidence(edges))

    started = time.time()
    result = walk_callers(index, [_seed("f.py", "hub")])

    assert result["total_found"] == 10_000 and len(result["callers"]) == 200 and result["truncated"] is True
    assert time.time() - started < 2

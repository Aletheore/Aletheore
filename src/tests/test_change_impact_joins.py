from aletheore.change_impact import Seed, affected_endpoints, affected_tests, importers_not_reached
from aletheore.trace_evidence.store import TraceStoreError


def _module(path, imported_by=()):
    return {"path": path, "imports": [], "imported_by": list(imported_by), "symbols": {"functions": [], "classes": []}}


def _section(edges):
    files: list[str] = []

    def fid(name):
        if name not in files:
            files.append(name)
        return files.index(name)

    rows = [[fid(e[0]), e[1], e[2], fid(e[3]), e[4], e[5], 0] for e in edges]
    return {"checked": True, "version": 2, "languages": ["python"], "files": files, "edges": rows, "truncated": False, "stats": {}}


def _endpoint(file, handler, path="/orders/<int:oid>", **kw):
    return {"method": "GET", "path": path, "framework": "flask_or_fastapi", "file": file, "line": 7, "handler": handler,
            "unresolved": kw.get("unresolved", False), "note": None}


def _evidence(modules=(), edges=(), endpoints=()):
    return {"repository": {"modules": list(modules), "api_endpoints": {"checked": True, "endpoints": list(endpoints)},
                           "call_graph": _section(edges)}}


def _seed(file, symbol, kind="modified"):
    return Seed(file, symbol, symbol, kind, (1, 5))


def _walk(*callers):
    return {"callers": [{"file": f, "symbol": s, "depth": d, "call_site": f"{f}:1", "via": "x", "confidence": "resolved", "seed": "x"}
                        for f, s, d in callers],
            "total_found": len(callers), "truncated": False, "depth_reached": 1, "depth_capped": False, "available": True}


NO_WALK = _walk()


# ---- endpoints ----

def test_endpoint_whose_handler_is_a_changed_symbol_is_affected(tmp_path):
    ev = _evidence(endpoints=[_endpoint("app/main.py", "get_order"), _endpoint("app/main.py", "other", "/other")])

    [entry] = affected_endpoints(ev, tmp_path, [_seed("app/main.py", "get_order")], NO_WALK)

    assert (entry["handler"], entry["via"], entry["depth"], entry["handler_mapped"]) == ("get_order", "changed", 0, True)
    assert (entry["method"], entry["path"], entry["file"]) == ("GET", "/orders/<int:oid>", "app/main.py")


def test_endpoint_reached_through_a_caller_chain(tmp_path):
    ev = _evidence(endpoints=[_endpoint("app/main.py", "get_order")])

    [entry] = affected_endpoints(ev, tmp_path, [_seed("app/svc.py", "total")], _walk(("app/main.py", "get_order", 1)))

    assert (entry["via"], entry["depth"]) == ("caller", 1)


def test_a_class_style_handler_matches_a_qualified_caller_name(tmp_path):
    ev = _evidence(endpoints=[_endpoint("app/cart.py", "checkout")])

    [entry] = affected_endpoints(ev, tmp_path, [_seed("app/svc.py", "total")], _walk(("app/cart.py", "Cart.checkout", 2)))

    assert (entry["via"], entry["depth"]) == ("caller", 2)


def test_a_handler_in_a_different_file_with_the_same_name_is_not_matched(tmp_path):
    ev = _evidence(endpoints=[_endpoint("app/other.py", "get_order")])

    assert affected_endpoints(ev, tmp_path, [_seed("app/main.py", "get_order")], NO_WALK) == []


def test_an_endpoint_whose_handler_cannot_be_mapped_is_listed_when_it_is_in_an_affected_file(tmp_path):
    ev = _evidence(endpoints=[_endpoint("app/a.py", "users#show", "/users/1", unresolved=True),
                              _endpoint("app/unrelated.py", "users#index", "/users", unresolved=True)])

    entries = affected_endpoints(ev, tmp_path, [_seed("app/a.py", "helper")], NO_WALK)

    assert [(e["file"], e["handler_mapped"], e["via"]) for e in entries] == [("app/a.py", False, "same file")]


def test_observed_traffic_is_attached_when_traces_were_ingested(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("aletheore.change_impact.load_traces", lambda repo: {"stored": True})
    monkeypatch.setattr("aletheore.change_impact.traffic_for_endpoint",
                        lambda stored, evidence, path: seen.append(path) or {"observed": True, "spans": 9, "status_codes": {"500": 2}})
    ev = _evidence(endpoints=[_endpoint("app/main.py", "get_order")])

    [entry] = affected_endpoints(ev, tmp_path, [_seed("app/main.py", "get_order")], NO_WALK)

    assert entry["observed_traffic"]["spans"] == 9
    assert seen == ["repository.api_endpoints.endpoints[0]"]


def test_without_ingested_traces_or_with_an_unreadable_store_observed_traffic_is_none(tmp_path, monkeypatch):
    ev = _evidence(endpoints=[_endpoint("app/main.py", "get_order")])
    monkeypatch.setattr("aletheore.change_impact.load_traces", lambda repo: None)
    [none_ingested] = affected_endpoints(ev, tmp_path, [_seed("app/main.py", "get_order")], NO_WALK)

    def broken(repo):
        raise TraceStoreError("unreadable")

    monkeypatch.setattr("aletheore.change_impact.load_traces", broken)
    [unreadable] = affected_endpoints(ev, tmp_path, [_seed("app/main.py", "get_order")], NO_WALK)

    assert none_ingested["observed_traffic"] is None and unreadable["observed_traffic"] is None


# ---- tests ----

def test_tests_by_call_path_use_test_paths_for_python_go_and_typescript(tmp_path):
    walk = _walk(("tests/test_svc.py", "test_total", 1), ("svc_test.go", "TestTotal", 1), ("svc.spec.ts", "total spec", 2),
                 ("app/main.py", "get_order", 1))

    result = affected_tests(_evidence(), tmp_path, [_seed("app/svc.py", "total")], walk)

    assert {(t["file"], t["depth"]) for t in result["by_call_path"]} == {("tests/test_svc.py", 1), ("svc_test.go", 1), ("svc.spec.ts", 2)}


def test_candidates_exclude_tests_already_found_by_call_path(tmp_path):
    modules = [_module("app/svc.py", imported_by=["tests/test_svc.py", "tests/test_other.py"]),
               _module("tests/test_svc.py"), _module("tests/test_other.py")]
    walk = _walk(("tests/test_svc.py", "test_total", 1))

    result = affected_tests(_evidence(modules), tmp_path, [_seed("app/svc.py", "total")], walk)

    assert [t["file"] for t in result["by_call_path"]] == ["tests/test_svc.py"]
    assert [t["file"] for t in result["candidates"]] == ["tests/test_other.py"]
    assert "imports" in result["candidates"][0]["basis"]


def test_untested_lists_changed_and_reached_symbols_with_no_test_reaching_them(tmp_path):
    edges = [("tests/test_svc.py", "test_total", 3, "app/svc.py", "total", 1),
             ("app/main.py", "get_order", 5, "app/svc.py", "total", 1)]
    walk = _walk(("tests/test_svc.py", "test_total", 1), ("app/main.py", "get_order", 1))
    seeds = [_seed("app/svc.py", "total"), _seed("app/svc.py", "helper")]

    result = affected_tests(_evidence(edges=edges), tmp_path, seeds, walk)

    assert {(u["symbol"], u["kind"]) for u in result["untested"]} == {("helper", "changed"), ("get_order", "caller")}


def test_a_removed_symbol_is_not_called_untested(tmp_path):
    result = affected_tests(_evidence(), tmp_path, [_seed("app/svc.py", "gone", kind="removed")], NO_WALK)

    assert result["untested"] == []


# ---- importers ----

def test_importers_exclude_files_already_reached_or_changed(tmp_path):
    modules = [_module("app/svc.py", imported_by=["app/main.py", "app/cli.py", "app/svc2.py"]), _module("app/main.py"),
               _module("app/cli.py"), _module("app/svc2.py")]
    seeds = [Seed("app/svc.py", None, None, "file", None), Seed("app/svc2.py", "x", "x", "symbol", (1, 2))]

    result = importers_not_reached(_evidence(modules), seeds, _walk(("app/main.py", "get_order", 1)))

    assert result == [{"file": "app/cli.py", "imports": "app/svc.py", "basis": "imports a changed file; not shown to call it"}]


def test_a_file_the_scan_does_not_know_has_no_importers_and_no_error(tmp_path):
    seeds = [Seed("brand_new.py", None, None, "new_code", None), Seed("deleted.py", None, None, "file", None)]

    assert importers_not_reached(_evidence([_module("app/svc.py")]), seeds, NO_WALK) == []


def test_a_module_level_change_in_an_existing_file_lists_its_importers(tmp_path):
    # lines outside any function (a constant, a class body, an import) seed the file as "new_code"; the file's importers
    # are the only reach the call graph can offer for such an edit, and dropping them left the answer empty
    modules = [_module("app/svc.py", imported_by=["app/main.py"]), _module("app/main.py")]
    seeds = [Seed("app/svc.py", None, None, "new_code", (1, 3))]

    result = importers_not_reached(_evidence(modules), seeds, NO_WALK)

    assert [(i["file"], i["imports"]) for i in result] == [("app/main.py", "app/svc.py")]


def _many_candidates():
    # 3 test files import svc directly (high confidence); 40 more reach it only through app/mid.py (lower confidence)
    direct = [f"tests/test_direct_{i}.py" for i in range(3)]
    indirect = [f"tests/test_indirect_{i:02d}.py" for i in range(40)]
    modules = [_module("app/svc.py", imported_by=["app/mid.py", *direct]), _module("app/mid.py", imported_by=indirect),
               *[_module(p) for p in direct + indirect]]
    return _evidence(modules), direct, indirect


def test_candidates_are_capped_high_confidence_first_with_an_exact_total(tmp_path):
    evidence, direct, _indirect = _many_candidates()

    result = affected_tests(evidence, tmp_path, [_seed("app/svc.py", "total")], NO_WALK, candidate_limit=10)

    listed = [c["file"] for c in result["candidates"]]
    assert len(listed) == 10 and listed[:3] == sorted(direct)  # the three strong ones always come first
    assert (result["candidates_total"], result["candidates_truncated"]) == (43, True)


def test_a_candidate_limit_of_none_lists_every_candidate(tmp_path):
    evidence, _d, _i = _many_candidates()

    result = affected_tests(evidence, tmp_path, [_seed("app/svc.py", "total")], NO_WALK, candidate_limit=None)

    assert len(result["candidates"]) == 43 and result["candidates_truncated"] is False


def test_the_default_candidate_limit_keeps_the_list_short(tmp_path):
    evidence, _d, _i = _many_candidates()

    result = affected_tests(evidence, tmp_path, [_seed("app/svc.py", "total")], NO_WALK)

    assert len(result["candidates"]) == 25 and result["candidates_total"] == 43


# ---- "untested" over a whole graph ----

def test_untested_covers_every_symbol_not_just_the_first_hundred(tmp_path):
    seeds = [_seed("app/big.py", f"fn{i:03d}") for i in range(300)]

    result = affected_tests(_evidence(), tmp_path, seeds, NO_WALK)

    assert len(result["untested"]) == 300
    assert "untested_truncated" not in result


def _reference_untested(evidence, seeds, walk, depth):
    """The straightforward definition: one reverse caller walk per symbol, tested if any test file is among its callers."""
    from aletheore.change_impact import CallIndex, walk_callers
    from aletheore.tests_for import _is_test_path

    index = CallIndex.from_evidence(evidence)
    considered = [(s.file, s.qual, "changed") for s in seeds if s.kind in ("symbol", "modified", "added") and s.qual and not _is_test_path(s.file)]
    considered += [(c["file"], c["symbol"], "caller") for c in walk["callers"] if not _is_test_path(c["file"])]
    out = []
    for file, qual, kind in dict.fromkeys(considered):
        reach = walk_callers(index, [Seed(file, qual, qual, "symbol", None)], depth=depth, limit=10**6)["callers"]
        if not any(_is_test_path(c["file"]) for c in reach):
            out.append({"file": file, "symbol": qual, "kind": kind})
    return out


def test_untested_matches_a_per_symbol_reference_on_random_graphs(tmp_path):
    import random

    rng = random.Random(11)
    files = ["app/a.py", "app/b.py", "app/c.py", "tests/test_a.py", "tests/test_b.py"]
    for trial in range(60):
        nodes = [(rng.choice(files), f"n{i}") for i in range(rng.randint(3, 14))]
        edges = [(*rng.choice(nodes), 1, *rng.choice(nodes), 1) for _ in range(rng.randint(0, 30))]
        evidence = _evidence(edges=edges)
        seeds = [_seed(f, n) for f, n in rng.sample(nodes, min(3, len(nodes))) if not f.startswith("tests/")]
        walk = _walk(*[(f, n, rng.randint(1, 3)) for f, n in rng.sample(nodes, min(4, len(nodes)))])
        depth = rng.randint(1, 4)

        got = affected_tests(evidence, tmp_path, seeds, walk, depth=depth)["untested"]

        assert sorted(map(str, got)) == sorted(map(str, _reference_untested(evidence, seeds, walk, depth))), (trial, edges, depth)


def test_untested_scales_to_a_large_graph(tmp_path):
    import random
    import time

    rng = random.Random(5)
    nodes = [(f"app/m{i % 400}.py", f"fn{i}") for i in range(20_000)] + [(f"tests/test_m{i}.py", f"test_{i}") for i in range(300)]
    edges = [(*rng.choice(nodes), 1, *nodes[rng.randrange(20_000)], 1) for _ in range(150_000)]
    seeds = [_seed(f, n) for f, n in nodes[:2000]]
    evidence = _evidence(edges=edges)
    started = time.time()

    result = affected_tests(evidence, tmp_path, seeds, NO_WALK)

    assert time.time() - started < 5
    assert len(result["untested"]) <= 2000

import json
from aletheore.map_model import build_map


def make_evidence(modules, edges=(), secrets=(), hotspots=(), dead=(), endpoints=()):
    return {
        "scanned_at": "2026-12-13T10:00:00+00:00",
        "repository": {
            "modules": [{"path": p, "symbols": {"functions": [{"name": "f"}] * n}} for p, n in modules],
            "dependency_graph": {"edges": [list(e) for e in edges]},
            "dead_code": {"unreachable_modules": [{"path": p} for p in dead]},
            "api_endpoints": {"endpoints": [{"file": p} for p in endpoints]},
        },
        "git": {"hotspots": [{"path": p, "churn_count": c} for p, c in hotspots]},
        "security": {"secrets": {"findings": list(secrets)}},
    }


THREE_DIRS = [
    ("src/aletheore/cli.py", 3),
    ("src/aletheore/scanner/graph.py", 2),
    ("src/aletheore/scanner/detect.py", 1),
    ("github-app/app_server/main.py", 4),
    ("github-app/scan_worker/jobs.py", 5),
    ("site/src/app/page.tsx", 1),
]


def by_id(result):
    return {n["id"]: n for n in result["nodes"]}


def test_groups_files_by_directory_depth():
    nodes = by_id(build_map(make_evidence(THREE_DIRS)))
    assert nodes["src/aletheore/scanner"]["files"] == 2
    assert nodes["github-app/app_server"]["files"] == 1
    assert nodes["github-app/scan_worker"]["funcs"] == 5
    assert nodes["src/aletheore"]["name"] == "aletheore"


def test_merges_beyond_max_nodes_into_other():
    result = build_map(make_evidence(THREE_DIRS), max_nodes=2)
    nodes = by_id(result)
    assert len(result["nodes"]) == 3
    assert "other" in nodes
    assert sum(n["files"] for n in result["nodes"]) == len(THREE_DIRS)


def test_edges_aggregate_counts_between_subsystems_and_skip_internal():
    edges = [
        ("src/aletheore/cli.py", "src/aletheore/scanner/graph.py"),
        ("src/aletheore/cli.py", "src/aletheore/scanner/detect.py"),
        ("src/aletheore/scanner/graph.py", "src/aletheore/scanner/detect.py"),
    ]
    result = build_map(make_evidence(THREE_DIRS, edges=edges))
    assert result["edges"] == [{"a": "src/aletheore", "b": "src/aletheore/scanner", "n": 2, "top": True}]


def test_layering_puts_importers_left_of_imported():
    edges = [("src/aletheore/cli.py", "src/aletheore/scanner/graph.py")]
    nodes = by_id(build_map(make_evidence(THREE_DIRS, edges=edges)))
    assert nodes["src/aletheore"]["col"] < nodes["src/aletheore/scanner"]["col"]


def test_cycle_does_not_raise_and_every_node_has_col_row():
    edges = [
        ("src/aletheore/cli.py", "src/aletheore/scanner/graph.py"),
        ("src/aletheore/scanner/graph.py", "src/aletheore/cli.py"),
    ]
    result = build_map(make_evidence(THREE_DIRS, edges=edges))
    for node in result["nodes"]:
        assert isinstance(node["col"], int) and isinstance(node["row"], int)


def test_zero_edges_and_single_dir():
    result = build_map(make_evidence([("a/x.py", 1), ("a/y.py", 1)]))
    assert result["edges"] == []
    assert [n["id"] for n in result["nodes"]] == ["a"]
    assert result["nodes"][0]["col"] == 0 and result["nodes"][0]["row"] == 0


def test_empty_repo_returns_empty_map():
    result = build_map(make_evidence([]))
    assert result["nodes"] == [] and result["edges"] == []


def test_badges_count_unaccepted_non_placeholder_secrets_only():
    secrets = [
        {"path": "github-app/scan_worker/jobs.py", "line": 1, "likely_placeholder": False, "accepted": False},
        {"path": "github-app/scan_worker/jobs.py", "line": 2, "likely_placeholder": True, "accepted": False},
        {"path": "github-app/scan_worker/jobs.py", "line": 3, "likely_placeholder": False, "accepted": True},
    ]
    nodes = by_id(build_map(make_evidence(THREE_DIRS, secrets=secrets)))
    assert nodes["github-app/scan_worker"]["secrets"] == 1
    assert nodes["github-app/app_server"]["secrets"] == 0


def test_churn_dead_and_endpoint_badges():
    result = build_map(
        make_evidence(
            THREE_DIRS,
            hotspots=[("github-app/scan_worker/jobs.py", 243)],
            dead=["site/src/app/page.tsx"],
            endpoints=["github-app/app_server/main.py"],
        )
    )
    nodes = by_id(result)
    assert nodes["github-app/scan_worker"]["churn"] == 243
    assert nodes["site/src"]["dead"] == 1
    assert nodes["github-app/app_server"]["endpoints"] == 1
    assert result["totals"]["files"] == len(THREE_DIRS)


def test_layout_is_deterministic_regardless_of_module_order():
    forward = build_map(make_evidence(THREE_DIRS))
    backward = build_map(make_evidence(list(reversed(THREE_DIRS))))
    assert forward["nodes"] == backward["nodes"]


NOISY = THREE_DIRS + [
    ("site/tests/a.test.ts", 1),
    ("github-app/tests/test_jobs.py", 2),
    ("benchmarks/pr-review-benchmark/scripts/run.py", 3),
]


def test_tests_and_benchmarks_are_hidden_by_default_and_counted():
    result = build_map(make_evidence(NOISY, edges=[("site/tests/a.test.ts", "site/src/app/page.tsx")]))
    ids = {n["id"] for n in result["nodes"]}
    assert "site/tests" not in ids and "github-app/tests" not in ids and "benchmarks/pr-review-benchmark" not in ids
    assert result["totals"]["files"] == len(THREE_DIRS)
    assert result["totals"]["hidden"] == 3
    assert result["edges"] == []


def test_include_tests_shows_them_again():
    result = build_map(make_evidence(NOISY), include_tests=True)
    ids = {n["id"] for n in result["nodes"]}
    assert "site/tests" in ids and "benchmarks/pr-review-benchmark" in ids
    assert result["totals"]["hidden"] == 0
    assert result["totals"]["files"] == len(NOISY)


def test_a_dir_that_merely_ends_in_tests_is_not_hidden():
    result = build_map(make_evidence([("app/Contests/x.py", 1), ("app/Protests/y.py", 1)]))
    assert result["totals"]["files"] == 2


import pytest

from aletheore.map_model import LENSES, lens_scores


def lens_map(**over):
    node = lambda i, **kw: {"id": i, "files": 4, "secrets": 0, "churn": 0, "dead": 0, "endpoints": 0, **kw}
    return {
        "nodes": [node("a", secrets=1), node("b", churn=300), node("c", dead=2, endpoints=5), node("d")],
        "totals": {"git_available": True, **over},
    }


def test_risk_lens_weights_secrets_over_churn():
    scores = lens_scores(lens_map(), "risk")["scores"]
    assert scores["a"] > scores["b"] > scores["d"]
    assert max(scores.values()) == 1.0


def test_each_lens_scores_its_own_signal():
    assert lens_scores(lens_map(), "hot")["scores"]["b"] == 1.0
    assert lens_scores(lens_map(), "hot")["scores"]["a"] == 0.0
    assert lens_scores(lens_map(), "dead")["scores"]["c"] == 1.0
    assert lens_scores(lens_map(), "endpoints")["scores"]["c"] == 1.0


def test_all_zero_scores_when_no_signal():
    empty = {"nodes": [{"id": "x", "files": 1, "secrets": 0, "churn": 0, "dead": 0, "endpoints": 0}], "totals": {"git_available": True}}
    result = lens_scores(empty, "risk")
    assert result["scores"] == {"x": 0.0} and result["available"] is True


def test_unknown_lens_raises():
    with pytest.raises(ValueError, match="lens"):
        lens_scores(lens_map(), "vibes")
    assert set(LENSES) == {"risk", "hot", "dead", "endpoints", "changed"}


def test_hot_lens_unavailable_without_git_returns_reason():
    result = lens_scores(lens_map(git_available=False), "hot")
    assert result["available"] is False and "git" in result["reason"].lower()
    assert all(v == 0.0 for v in result["scores"].values())


def test_totals_report_whether_git_history_exists():
    assert build_map(make_evidence(THREE_DIRS))["totals"]["git_available"] is False
    with_git = make_evidence(THREE_DIRS, hotspots=[("src/aletheore/cli.py", 3)])
    assert build_map(with_git)["totals"]["git_available"] is True


import time


def generated(n_files, n_dirs, seed=7):
    import random

    rng = random.Random(seed)
    paths = [f"pkg{i % n_dirs}/core/file{i}.py" for i in range(n_files)]
    edges = {(rng.choice(paths), rng.choice(paths)) for _ in range(n_files * 3)}
    return make_evidence([(p, 2) for p in paths], edges=[e for e in edges if e[0] != e[1]])


def test_node_count_never_exceeds_cap_on_30_400_and_3000_files():
    for files, dirs in ((30, 5), (400, 40), (3000, 150)):
        result = build_map(generated(files, dirs))
        assert len(result["nodes"]) <= 29  # 20 plus up to 8 split-out directories plus "other"
        assert sum(n["files"] for n in result["nodes"]) == files


def test_build_map_under_one_second_for_3000_files():
    ev = generated(3000, 150)
    start = time.perf_counter()
    build_map(ev)
    assert time.perf_counter() - start < 1.0


def test_edges_flag_the_strongest_sixty_and_report_pruning():
    result = build_map(generated(3000, 150))
    assert result["pruned"] is True
    strong = [e for e in result["edges"] if e["top"]]
    assert len(strong) == 60
    weakest_strong = min(e["n"] for e in strong)
    assert all(e["n"] <= weakest_strong for e in result["edges"] if not e["top"])


def test_small_maps_are_not_pruned():
    result = build_map(make_evidence(THREE_DIRS, edges=[("src/aletheore/cli.py", "src/aletheore/scanner/graph.py")]))
    assert result["pruned"] is False
    assert all(e["top"] for e in result["edges"])


def test_endpoints_lens_unavailable_when_mapping_was_skipped():
    model = lens_map(endpoints_checked=False)
    result = lens_scores(model, "endpoints")
    assert result["available"] is False and "skipped" in result["reason"].lower()
    assert lens_scores(lens_map(endpoints_checked=True), "endpoints")["available"] is True


def test_changed_lens_scores_by_changed_files_per_subsystem():
    model = lens_map()
    model["nodes"][0]["changed"] = 1
    model["nodes"][2]["changed"] = 4
    result = lens_scores(model, "changed")
    assert result["scores"]["c"] == 1.0 and 0 < result["scores"]["a"] < 1 and result["scores"]["d"] == 0.0


def test_changed_lens_unavailable_when_nothing_to_compare_with():
    model = lens_map()
    model["changes"] = {"unavailable": "no earlier scan"}
    result = lens_scores(model, "changed")
    assert result["available"] is False and result["reason"] == "no earlier scan"


# ---------------------------------------------------------------- naming and splitting (Task 9)
def _ev(paths):
    return {"repository": {"modules": [{"path": p, "imports": [], "imported_by": [], "symbols": {}} for p in paths],
                           "dependency_graph": {"edges": []}}}


def test_leftover_files_split_by_top_directory_instead_of_one_big_other():
    from aletheore.map_model import assign_nodes

    paths = [f"big{i}/sub/f{j}.py" for i in range(20) for j in range(5)]          # 20 kept subsystems
    paths += [f"tools/a{j}/x.py" for j in range(4)] + [f"scripts/b{j}/x.py" for j in range(3)] + ["misc/one.py"]
    owner = assign_nodes(_ev(paths))
    assert owner["tools/a0/x.py"] == "tools" and owner["scripts/b2/x.py"] == "scripts"
    assert owner["misc/one.py"] == "other"


def test_duplicate_leaf_names_are_disambiguated():
    ev = _ev([f"{pkg}/core/f{i}.py" for pkg in ("billing", "users") for i in range(3)])
    names = {n["id"]: n["name"] for n in build_map(ev)["nodes"]}
    assert names["billing/core"] == "billing/core" and names["users/core"] == "users/core"


# ---------------------------------------------------------------- monorepo packages (Task 9, found on the zod scan)
def _mono(paths, packages):
    ev = _ev(paths)
    ev["repository"]["monorepo"] = {"detected": True, "workspaces": [], "packages": packages}
    return ev


PKGS = [{"path": ".", "manifests": ["package.json"]},
        {"path": "packages/docs", "manifests": ["package.json"], "name": "@acme/docs"},
        {"path": "packages/core", "manifests": ["package.json"], "name": "core"}]


def test_monorepo_packages_become_subsystems_named_by_package():
    paths = [f"packages/docs/content/a/p{i}.ts" for i in range(4)] + [f"packages/core/src/x{i}.ts" for i in range(4)]
    result = build_map(_mono(paths, PKGS))
    names = {n["id"]: n["name"] for n in result["nodes"]}
    assert names == {"packages/docs": "@acme/docs", "packages/core": "core"}


def test_a_big_package_splits_into_its_inner_directories_skipping_src():
    paths = [f"packages/core/src/v4/classic/c{i}.ts" for i in range(40)] + \
            [f"packages/core/src/v4/locales/l{i}.ts" for i in range(30)] + ["packages/core/src/index.ts"]
    result = build_map(_mono(paths, PKGS))
    names = {n["id"]: n["name"] for n in result["nodes"]}
    assert names["packages/core/src/v4/classic"] == "core: v4/classic"
    assert names["packages/core/src/v4/locales"] == "core: v4/locales"
    assert names["packages/core"] == "core"            # the loose index.ts keeps the package node


def test_single_package_repos_are_unchanged():
    ev = _mono([f"app/web/f{i}.py" for i in range(3)], [{"path": ".", "manifests": ["pyproject.toml"]}])
    assert [n["id"] for n in build_map(ev)["nodes"]] == ["app/web"] or [n["id"] for n in build_map(ev)["nodes"]] == ["app"]


def test_big_package_without_src_keeps_a_slash_in_inner_ids():
    packages = [{"path": ".", "manifests": ["package.json"]}, {"path": "site", "manifests": ["package.json"], "name": "site"},
                {"path": "lib", "manifests": ["pyproject.toml"], "name": "lib"}]
    paths = [f"site/scripts/s{i}.ts" for i in range(40)] + [f"site/pages/p{i}.ts" for i in range(30)]
    ids = {n["id"] for n in build_map(_mono(paths, packages))["nodes"]}
    assert ids == {"site/scripts", "site/pages"}


# ---------------------------------------------------------------- layout stability (Task 14)
def _grid(sizes):
    """Independent subsystems (all in column 0) with the given file counts."""
    return _ev([f"p{name}/core/f{i}.py" for name, n in sizes.items() for i in range(n)])


def _positions(ev):
    return {n["id"]: (n["col"], n["row"]) for n in build_map(ev)["nodes"]}


def test_layout_identical_for_identical_evidence():
    ev = _grid({"a": 5, "b": 4, "c": 3})
    assert _positions(ev) == _positions(ev)


def test_node_order_independent_of_input_order():
    import random

    ev = _grid({"a": 5, "b": 4, "c": 3, "d": 6})
    shuffled = json.loads(json.dumps(ev))
    random.Random(3).shuffle(shuffled["repository"]["modules"])
    assert _positions(ev) == _positions(shuffled)


def test_a_small_change_does_not_reshuffle_rows():
    before = _positions(_grid({"a": 5, "b": 4, "c": 3}))
    after = _positions(_grid({"a": 5, "b": 6, "c": 3}))      # b overtakes a in size; nobody should swap places
    assert before == after


def test_a_new_file_moves_at_most_two_nodes():
    base = {"a": 5, "b": 4, "c": 3, "d": 3, "e": 2}
    before = _positions(_grid(base))
    after = _positions(_grid({**base, "c": 4}))
    assert sum(before[k] != after[k] for k in before) <= 2


def _chain_ev(extra_files=()):
    """a -> b -> c as import chain between subsystems, plus any extra files."""
    mods = []
    for sub, imports in (("pa/core", ["pb/core/f0.py"]), ("pb/core", ["pc/core/f0.py"]), ("pc/core", [])):
        for i in range(3):
            mods.append({"path": f"{sub}/f{i}.py", "imports": imports if i == 0 else [], "imported_by": [], "symbols": {}})
    mods += [{"path": p, "imports": [], "imported_by": [], "symbols": {}} for p in extra_files]
    edges = [["pa/core/f0.py", "pb/core/f0.py"], ["pb/core/f0.py", "pc/core/f0.py"]]
    return {"repository": {"modules": mods, "dependency_graph": {"edges": edges}}}


def _prior(ev):
    return {n["id"]: [n["col"], n["row"]] for n in build_map(ev)["nodes"]}


def test_prior_layout_keeps_old_positions_when_a_node_appears():
    before = _chain_ev()
    prior = _prior(before)
    after = _chain_ev(["pz/core/f0.py", "pz/core/f1.py", "pz/core/f2.py"])   # a new unconnected subsystem
    plain = {n["id"]: [n["col"], n["row"]] for n in build_map(after)["nodes"]}
    sticky = {n["id"]: [n["col"], n["row"]] for n in build_map(after, prior_layout=prior)["nodes"]}
    assert all(sticky[k] == prior[k] for k in prior)                      # nothing that was there moved
    assert sticky["pz/core"] not in [sticky[k] for k in prior]            # and the newcomer did not land on top of one
    assert plain  # the non-sticky layout is still available


def test_prior_layout_is_dropped_when_a_newcomer_has_no_room():
    ev = _chain_ev()
    prior = _prior(ev)                                      # pa is in column 0: nothing fits left of it
    ev["repository"]["modules"] += [{"path": f"pz/core/f{i}.py", "imports": ["pa/core/f0.py"] if i == 0 else [],
                                     "imported_by": [], "symbols": {}} for i in range(3)]
    ev["repository"]["dependency_graph"]["edges"].append(["pz/core/f0.py", "pa/core/f0.py"])
    cols = {n["id"]: n["col"] for n in build_map(ev, prior_layout=prior)["nodes"]}
    assert cols["pz/core"] < cols["pa/core"] < cols["pb/core"] < cols["pc/core"]   # every arrow still points right


def test_layout_file_round_trip_and_written_by_save_snapshot(tmp_path):
    from aletheore.history import save_snapshot
    from aletheore.map_layout import load_layout

    ev = _chain_ev()
    ev["scanned_at"] = "2026-12-01T00:00:00+00:00"
    assert load_layout(tmp_path) is None
    save_snapshot(ev, tmp_path)
    assert load_layout(tmp_path) == _prior(ev)
    (tmp_path / ".aletheore" / "map-layout.json").write_text("not json")
    assert load_layout(tmp_path) is None                                    # damaged file is ignored, not fatal


# ---------------------------------------------------------------- layout limits (follow-up to Task 14)
def _many(sizes):
    return _ev([f"p{name}/core/f{i}.py" for name, n in sizes.items() for i in range(n)])


def test_a_subsystem_near_the_node_cap_is_not_dropped_by_a_one_file_swing():
    sizes = {f"s{i:02d}": 30 - i for i in range(22)}          # 22 subsystems, the 20 largest are kept
    first = build_map(_many(sizes))
    ids = {n["id"] for n in first["nodes"] if n["id"].startswith("p") and n["id"].endswith("/core")}
    assert "ps19/core" in ids and "ps20/core" not in ids
    prior = {n["id"]: [n["col"], n["row"]] for n in first["nodes"]}
    # ps20 grows by two files and overtakes ps19: without hysteresis ps19 would vanish into "other"
    swung = build_map({**_many({**sizes, "s20": 12})}, prior_layout=prior)
    assert {n["id"] for n in swung["nodes"]} >= ids


def test_prior_travels_inside_the_evidence_so_every_caller_agrees():
    from aletheore.map_model import assign_nodes

    sizes = {f"s{i:02d}": 30 - i for i in range(22)}
    first = build_map(_many(sizes))
    prior = {n["id"]: [n["col"], n["row"]] for n in first["nodes"]}
    ev = _many({**sizes, "s20": 12})
    ev["_map_prior"] = prior
    assert assign_nodes(ev)["ps19/core/f0.py"] == "ps19/core"
    assert "ps19/core" in {n["id"] for n in build_map(ev)["nodes"]}


def test_an_import_that_reverses_direction_does_not_move_boxes():
    ev = _chain_ev()
    prior = _prior(ev)
    ev["repository"]["modules"][6]["imports"] = ["pa/core/f0.py"]            # pc now also imports pa: a cycle
    ev["repository"]["dependency_graph"]["edges"].append(["pc/core/f0.py", "pa/core/f0.py"])
    after = {n["id"]: [n["col"], n["row"]] for n in build_map(ev, prior_layout=prior)["nodes"]}
    assert after == prior


def test_first_rescan_bootstraps_from_the_previous_snapshot(tmp_path):
    from aletheore.history import save_snapshot
    from aletheore.map_layout import prior_for

    old = _chain_ev()
    old["scanned_at"] = "2026-12-01T00:00:00+00:00"
    new = _chain_ev(["pz/core/f0.py", "pz/core/f1.py", "pz/core/f2.py"])
    new["scanned_at"] = "2026-12-02T00:00:00+00:00"
    save_snapshot(old, tmp_path)
    (tmp_path / ".aletheore" / "map-layout.json").unlink()              # a repo scanned before layouts were saved
    assert prior_for(tmp_path, new) == _prior(old)


def test_concurrent_save_layout_calls_do_not_race(tmp_path):
    import threading
    from aletheore.map_layout import load_layout, save_layout

    ev = _chain_ev()
    errors = []

    def worker():
        try:
            for _ in range(25):
                save_layout(ev, tmp_path)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert errors == []
    assert load_layout(tmp_path) == _prior(ev)

from pathlib import Path

import pytest

from aletheore.change_impact import ImpactError, Seed, resolve_seeds, scan_side
from aletheore.diff_symbols import FileChange, Hunk

HEAD = "a" * 40
BASE = "b" * 40
LONG_AGO = "2000-01-01T00:00:00+00:00"  # a file written now was modified after this scan
FAR_FUTURE = "2999-01-01T00:00:00+00:00"  # a file written now was not modified after this scan


def _fn(name, start, end):
    return {"name": name, "start_line": start, "end_line": end}


def _module(path, functions, classes=()):
    return {"path": path, "symbols": {"functions": list(functions), "classes": [
        {"name": n, "start_line": s, "end_line": e} for n, s, e in classes], "constants": []}}


def _evidence(modules, *, commit=HEAD, dirty=False, scanned_at=LONG_AGO, with_state=True):
    ev = {"repository": {"modules": modules}, "scanned_at": scanned_at}
    if with_state:
        ev["scan_state"] = {"commit": commit, "dirty": dirty}
    return ev


def _repo(tmp_path: Path, *paths: str) -> Path:
    for rel in paths:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n", encoding="utf-8")
    return tmp_path


A = _module("a.py", [_fn("one", 1, 5), _fn("two", 7, 12), _fn("apply", 20, 25)], classes=[("Billing", 18, 30)])


# ---- targets ----

def test_file_target_seeds_the_file_and_every_function_in_it(tmp_path):
    seeds, warnings = resolve_seeds(_evidence([A]), _repo(tmp_path, "a.py"), targets=["a.py"])

    assert (seeds[0].kind, seeds[0].file, seeds[0].symbol) == ("file", "a.py", None)
    assert {(s.kind, s.symbol, s.lines) for s in seeds[1:]} == {("symbol", "one", (1, 5)), ("symbol", "two", (7, 12)), ("symbol", "apply", (20, 25))}
    assert warnings == []


def test_file_symbol_target_matches_a_bare_or_a_qualified_name(tmp_path):
    bare, _ = resolve_seeds(_evidence([A]), _repo(tmp_path, "a.py"), targets=["a.py:apply"])
    qualified, _ = resolve_seeds(_evidence([A]), tmp_path, targets=["a.py:Billing.apply"])

    assert [(s.symbol, s.lines) for s in bare] == [("apply", (20, 25))] == [(s.symbol, s.lines) for s in qualified]


def test_an_ambiguous_bare_name_is_an_error_listing_the_candidates(tmp_path):
    module = _module("a.py", [_fn("run", 2, 4), _fn("run", 12, 14)], classes=[("A", 1, 5), ("B", 10, 15)])

    with pytest.raises(ImpactError, match=r"A\.run.*B\.run|B\.run.*A\.run"):
        resolve_seeds(_evidence([module]), _repo(tmp_path, "a.py"), targets=["a.py:run"])


def test_unknown_file_or_symbol_is_an_error_naming_it(tmp_path):
    with pytest.raises(ImpactError, match="nope.py"):
        resolve_seeds(_evidence([A]), tmp_path, targets=["nope.py"])
    with pytest.raises(ImpactError, match="missing_fn"):
        resolve_seeds(_evidence([A]), tmp_path, targets=["a.py:missing_fn"])


# ---- scan_side: which code does the scan describe? ----

def _change(path="a.py", **kw):
    return FileChange(path, kw.get("old_path", path), kw.get("status", "modified"), kw.get("hunks", [Hunk(2, 1, 2, 1)]))


@pytest.mark.parametrize("commit,dirty,scanned_at,expected", [
    (HEAD, False, LONG_AGO, "old"),      # scanned at HEAD, file edited since: the scan holds HEAD's version
    (HEAD, True, FAR_FUTURE, "new"),     # scanned with the edits in place
    (HEAD, True, LONG_AGO, "stale"),     # dirty scan and edited again since: content unknown
    (HEAD, False, FAR_FUTURE, "stale"),  # clean scan, yet the file differs from HEAD: mtimes cannot be trusted
    (BASE, False, LONG_AGO, "stale"),    # scanned at some other commit
])
def test_scan_side_for_a_working_tree_diff(tmp_path, commit, dirty, scanned_at, expected):
    repo = _repo(tmp_path, "a.py")

    side = scan_side(_evidence([A], commit=commit, dirty=dirty, scanned_at=scanned_at), repo, _change(), base_commit=None, head_commit=HEAD)

    assert side == expected


@pytest.mark.parametrize("commit,dirty,expected", [
    (BASE, False, "old"),
    (HEAD, False, "new"),
    (HEAD, True, "stale"),
    ("c" * 40, False, "stale"),
])
def test_scan_side_for_a_commit_range_diff(tmp_path, commit, dirty, expected):
    repo = _repo(tmp_path, "a.py")

    assert scan_side(_evidence([A], commit=commit, dirty=dirty), repo, _change(), base_commit=BASE, head_commit=HEAD) == expected


def test_scan_side_is_stale_without_scan_state_or_with_unknown_values(tmp_path):
    repo = _repo(tmp_path, "a.py")

    assert scan_side(_evidence([A], with_state=False), repo, _change(), base_commit=None, head_commit=HEAD) == "stale"
    assert scan_side(_evidence([A], commit=None, dirty=None), repo, _change(), base_commit=None, head_commit=HEAD) == "stale"


# ---- diffs ----

def _seeds(tmp_path, change, **ev):
    return resolve_seeds(_evidence([A], **ev), _repo(tmp_path, "a.py"), changes=[change], head_commit=HEAD)


def test_hunk_inside_a_function_seeds_it_as_modified_on_the_old_side(tmp_path):
    seeds, warnings = _seeds(tmp_path, _change(hunks=[Hunk(8, 2, 8, 3)]))  # lines 8-9 of two()

    assert [(s.kind, s.symbol, s.lines) for s in seeds] == [("modified", "two", (7, 12))]
    assert warnings == []


def test_hunk_on_the_new_side_uses_the_new_line_numbers(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(40, 1, 3, 1)]), dirty=True, scanned_at=FAR_FUTURE)  # old line 40 is nowhere, new line 3 is in one()

    assert [(s.kind, s.symbol) for s in seeds] == [("modified", "one")]


def test_a_hunk_across_two_functions_seeds_both(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(4, 5, 4, 5)]))  # lines 4-8: end of one(), gap, start of two()

    assert {s.symbol for s in seeds if s.kind == "modified"} == {"one", "two"}


def test_lines_outside_any_function_seed_the_file_as_new_code(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(14, 2, 14, 3)]))  # old lines 14-15, between two() and Billing

    assert [(s.kind, s.file, s.symbol, s.lines) for s in seeds] == [("new_code", "a.py", None, (14, 15))]


def test_a_hunk_that_deletes_a_whole_function_is_removed(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(7, 6, 6, 0)]))  # all of two(), lines 7-12

    assert [(s.kind, s.symbol) for s in seeds] == [("removed", "two")]


def test_a_hunk_that_inserts_a_whole_function_on_the_new_side_is_added(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(6, 0, 7, 6)]), dirty=True, scanned_at=FAR_FUTURE)

    assert [(s.kind, s.symbol) for s in seeds] == [("added", "two")]


def test_deleted_file_seeds_removed_symbols_and_the_file(tmp_path):
    change = FileChange("a.py", "a.py", "deleted", [Hunk(1, 30, 0, 0)])

    seeds, _ = _seeds(tmp_path, change)

    assert ("file", None) in {(s.kind, s.symbol) for s in seeds}
    assert {s.symbol for s in seeds if s.kind == "removed"} == {"one", "two", "apply"}


def test_added_file_is_new_code_with_no_symbols(tmp_path):
    change = FileChange("b.py", None, "added", [Hunk(0, 0, 1, 3)])

    seeds, _ = resolve_seeds(_evidence([A]), _repo(tmp_path, "b.py"), changes=[change], head_commit=HEAD)

    assert [(s.kind, s.file, s.symbol) for s in seeds] == [("new_code", "b.py", None)]


def test_renamed_file_uses_the_old_path_for_old_side_lookups(tmp_path):
    change = FileChange("renamed.py", "a.py", "renamed", [Hunk(8, 1, 8, 1)])

    seeds, warnings = resolve_seeds(_evidence([A]), _repo(tmp_path, "renamed.py"), changes=[change], head_commit=HEAD)

    assert [(s.kind, s.file, s.symbol) for s in seeds] == [("modified", "a.py", "two")]
    assert any("renamed" in w and "a.py" in w and "renamed.py" in w for w in warnings)


def test_stale_scan_gives_a_warning_and_no_guessed_symbols(tmp_path):
    seeds, warnings = _seeds(tmp_path, _change(hunks=[Hunk(8, 1, 8, 1)]), with_state=False)

    assert [(s.kind, s.symbol) for s in seeds] == [("file", None)]
    assert any("aletheore scan" in w for w in warnings)


def test_non_source_files_in_the_diff_are_ignored(tmp_path):
    changes = [FileChange("README.md", "README.md", "modified", [Hunk(1, 1, 1, 1)]),
               FileChange("logo.png", "logo.png", "modified", [Hunk(1, 1, 1, 1)])]

    seeds, warnings = resolve_seeds(_evidence([A]), tmp_path, changes=changes, head_commit=HEAD)

    assert seeds == [] and warnings == []


def test_a_source_file_missing_from_the_scan_is_a_warning_not_an_error(tmp_path):
    change = FileChange("unscanned.py", "unscanned.py", "modified", [Hunk(1, 1, 1, 1)])

    seeds, warnings = resolve_seeds(_evidence([A]), _repo(tmp_path, "unscanned.py"), changes=[change], head_commit=HEAD)

    assert seeds == [] and any("unscanned.py" in w and "not in the scan" in w for w in warnings)


def test_seeds_are_not_duplicated_when_hunks_overlap_one_function(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(8, 1, 8, 1), Hunk(10, 1, 10, 1)]))

    assert [(s.kind, s.symbol) for s in seeds] == [("modified", "two")]


def test_same_name_methods_in_different_classes_keep_separate_seeds(tmp_path):
    from aletheore.change_impact import change_impact

    module = _module("a.py", [_fn("run", 2, 4), _fn("run", 12, 14)], classes=[("A", 1, 5), ("B", 10, 15)])
    ev = _evidence([module])
    ev["repository"]["call_graph"] = {
        "checked": True,
        "languages": ["python"],
        "files": ["a.py", "caller_b.py"],
        "edges": [[1, "go", 3, 0, "B.run", 12, 1]],
    }
    repo = _repo(tmp_path, "a.py")

    by_targets, _ = resolve_seeds(ev, repo, targets=["a.py:A.run", "a.py:B.run"])
    assert [(s.kind, s.symbol, s.lines) for s in by_targets] == [
        ("symbol", "run", (2, 4)),
        ("symbol", "run", (12, 14)),
    ]

    whole_file, _ = resolve_seeds(ev, repo, targets=["a.py"])
    assert [(s.kind, s.symbol, s.lines) for s in whole_file if s.symbol == "run"] == [
        ("symbol", "run", (2, 4)),
        ("symbol", "run", (12, 14)),
    ]

    by_diff, _ = resolve_seeds(ev, repo, changes=[_change(hunks=[Hunk(2, 1, 2, 1), Hunk(12, 1, 12, 1)])], head_commit=HEAD)
    assert [(s.kind, s.symbol, s.lines) for s in by_diff] == [
        ("modified", "run", (2, 4)),
        ("modified", "run", (12, 14)),
    ]

    impact = change_impact(ev, repo, targets=["a.py:A.run", "a.py:B.run"])
    assert [(c["file"], c["symbol"], c["via"]) for c in impact["callers"]["callers"]] == [
        ("caller_b.py", "go", "a.py:B.run"),
    ]


# ---- a hunk of any size is mapped without a cap ----

def test_a_huge_hunk_is_mapped_without_a_cap_or_a_warning(tmp_path):
    import time

    functions = [_fn(f"f{i}", i * 5 + 1, i * 5 + 5) for i in range(2000)]  # lines 1-10000
    change = _change(hunks=[Hunk(1, 50000, 1, 50000)])
    started = time.time()

    seeds, warnings = resolve_seeds(_evidence([_module("a.py", functions)]), _repo(tmp_path, "a.py"), changes=[change], head_commit=HEAD)

    assert {s.symbol for s in seeds if s.kind == "modified"} == {f"f{i}" for i in range(2000)}
    assert [s.lines for s in seeds if s.kind == "new_code"] == [(10001, 50000)]  # past the last function: new code, not dropped
    assert warnings == []
    assert time.time() - started < 2


def test_a_hunk_at_the_top_of_a_file_does_not_report_line_zero(tmp_path):
    seeds, _ = _seeds(tmp_path, _change(hunks=[Hunk(0, 0, 1, 2)]))  # an insertion before line 1

    assert [(s.kind, s.symbol) for s in seeds] == [("modified", "one")]  # line 1 is in one(); there is no line 0 to report
    assert all(s.lines is None or s.lines[0] >= 1 for s in seeds)


def test_the_mapping_matches_a_per_line_reference_on_random_nested_layouts(tmp_path):
    import random

    rng = random.Random(3)
    for trial in range(150):
        functions, cursor = [], 1
        for i in range(rng.randint(0, 6)):
            start = cursor + rng.randint(0, 3)
            end = start + rng.randint(0, 8)
            functions.append(_fn(f"f{trial}_{i}", start, end))
            if rng.random() < 0.5:  # a nested function inside the one just made
                inner_start = start + rng.randint(0, max(0, end - start))
                functions.append(_fn(f"f{trial}_{i}n", inner_start, min(end, inner_start + rng.randint(0, 3))))
            cursor = end + 1
        lo = rng.randint(1, 40)
        hunk = Hunk(lo, rng.randint(1, 15), lo, rng.randint(1, 15))
        expected_touched, expected_outside = set(), []
        for line in range(hunk.old_start, hunk.old_start + hunk.old_len):
            inside = [f for f in functions if f["start_line"] <= line <= f["end_line"]]
            if inside:
                expected_touched.add(min(inside, key=lambda f: (f["end_line"] - f["start_line"], functions.index(f)))["name"])
            else:
                expected_outside.append(line)

        seeds, _ = resolve_seeds(_evidence([_module("a.py", functions)]), _repo(tmp_path, "a.py"), changes=[_change(hunks=[hunk])], head_commit=HEAD)

        assert {s.symbol for s in seeds if s.symbol} == expected_touched, (trial, functions, hunk)
        outside = [s.lines for s in seeds if s.kind == "new_code"]
        assert outside == ([(min(expected_outside), max(expected_outside))] if expected_outside else []), (trial, functions, hunk)


# ---- a target whose path contains a colon ----

def test_a_path_that_contains_a_colon_is_found_whole_and_with_a_symbol(tmp_path):
    odd = _module("weird:name/mod.py", [_fn("go", 1, 4)])
    ev = _evidence([odd])

    whole, _ = resolve_seeds(ev, tmp_path, targets=["weird:name/mod.py"])
    with_symbol, _ = resolve_seeds(ev, tmp_path, targets=["weird:name/mod.py:go"])

    assert (whole[0].kind, whole[0].file) == ("file", "weird:name/mod.py")
    assert [(s.file, s.symbol) for s in with_symbol] == [("weird:name/mod.py", "go")]


def test_the_longest_known_path_wins_when_two_split_points_are_possible(tmp_path):
    short = _module("a.py", [_fn("b", 1, 2)])
    long_ = _module("a.py:b", [_fn("c", 1, 2)])

    seeds, _ = resolve_seeds(_evidence([short, long_]), tmp_path, targets=["a.py:b:c"])

    assert [(s.file, s.symbol) for s in seeds] == [("a.py:b", "c")]


def test_an_unknown_target_with_colons_is_named_whole_in_the_error(tmp_path):
    with pytest.raises(ImpactError, match=r"x:y:z\.py"):
        resolve_seeds(_evidence([A]), tmp_path, targets=["x:y:z.py"])

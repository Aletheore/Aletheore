"""Scoring helpers for the change-impact benchmark. Run: pytest benchmarks/change-impact/test_bench_scoring.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from scoring import aggregate, ground_truth, score  # noqa: E402


def _is_source(path):
    return path.endswith((".py", ".go"))


def _is_test(path):
    return "/tests/" in path or path.startswith("tests/") or path.endswith("_test.go") or "test_" in path.split("/")[-1]


def test_precision_and_recall_on_hand_built_sets():
    result = score({"a.py", "b.py", "c.py", "d.py"}, {"a.py", "b.py", "x.py"})

    assert result == {"size": 4, "hits": 2, "precision": 0.5, "recall": 2 / 3}


def test_empty_prediction_has_no_precision_and_zero_recall_not_a_division_error():
    result = score(set(), {"a.py"})

    assert result["precision"] is None and result["recall"] == 0.0 and result["size"] == 0


def test_empty_truth_has_no_recall():
    result = score({"a.py"}, set())

    assert result["recall"] is None and result["precision"] == 0.0


def test_seed_file_is_excluded_from_ground_truth_and_tests_are_separate():
    changes = [("M", "src/a.py"), ("M", "src/b.py"), ("M", "tests/test_a.py")]

    files, tests = ground_truth(changes, "src/a.py", _is_source, _is_test)

    assert files == {"src/b.py"} and tests == {"tests/test_a.py"}


def test_non_source_files_are_not_ground_truth():
    changes = [("M", "src/b.py"), ("M", "README.md"), ("M", "docs/x.rst"), ("M", "tests/data.json")]

    files, tests = ground_truth(changes, "src/a.py", _is_source, _is_test)

    assert files == {"src/b.py"} and tests == set()


def test_added_deleted_and_renamed_files_are_not_ground_truth():
    # they do not exist at the parent under that name, so a prediction made from the parent cannot name them
    changes = [("A", "src/new.py"), ("D", "src/old.py"), ("R", "src/renamed.py"), ("A", "tests/test_new.py"), ("M", "src/b.py")]

    files, tests = ground_truth(changes, "src/a.py", _is_source, _is_test)

    assert files == {"src/b.py"} and tests == set()


def test_aggregate_averages_precision_only_where_defined_and_counts_empty_rate():
    rows = [score({"a", "b"}, {"a"}), score(set(), {"a"}), score({"a"}, {"a"})]

    result = aggregate(rows)

    assert result["n"] == 3
    assert result["precision"] == (0.5 + 1.0) / 2          # the empty prediction has no precision
    assert result["recall"] == (1.0 + 0.0 + 1.0) / 3       # but it counts as zero recall
    assert result["empty_rate"] == 1 / 3 and result["hit_rate"] == 2 / 3
    assert result["mean_size"] == 1.0


def test_aggregate_of_nothing_is_all_none_not_an_error():
    assert aggregate([]) == {"n": 0, "precision": None, "recall": None, "hit_rate": None, "empty_rate": None, "mean_size": None}


def test_aggregate_skips_rows_without_truth_for_recall_and_hit_rate():
    rows = [score({"a"}, set()), score({"a"}, {"a"})]

    result = aggregate(rows)

    assert result["recall"] == 1.0 and result["hit_rate"] == 1.0  # only the row that has something to find


def test_spearman_is_one_for_a_monotone_relation_and_minus_one_for_its_reverse():
    from bench import _spearman

    assert _spearman([(1, 10), (2, 20), (3, 30), (4, 40)]) == 1.0
    assert _spearman([(1, 40), (2, 30), (3, 20), (4, 10)]) == -1.0


def test_spearman_handles_ties_and_has_no_value_for_a_constant_or_tiny_sample():
    from bench import _spearman

    assert _spearman([(1, 5), (1, 5), (1, 5)]) is None      # no variation: undefined, not a division error
    assert _spearman([(1, 1), (2, 2)]) is None              # fewer than three points
    assert 0 < _spearman([(1, 1), (1, 2), (2, 2), (3, 4)]) <= 1

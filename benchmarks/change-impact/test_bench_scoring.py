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


# ---- calibration statistics ----

def test_auc_is_one_for_a_perfect_ranking_zero_for_a_reversed_one_and_half_for_no_information():
    from scoring import auc

    assert auc([1, 2, 3, 4], [0, 0, 1, 1]) == 1.0
    assert auc([4, 3, 2, 1], [0, 0, 1, 1]) == 0.0
    assert auc([5, 5, 5, 5], [0, 1, 0, 1]) == 0.5


def test_auc_counts_a_tie_between_a_positive_and_a_negative_as_half():
    from scoring import auc

    assert auc([1, 2, 2, 3], [0, 0, 1, 1]) == (4 - 0.5) / 4  # one of the four positive/negative pairs is tied


def test_auc_is_undefined_without_both_classes():
    from scoring import auc

    assert auc([1, 2, 3], [1, 1, 1]) is None
    assert auc([1, 2, 3], [0, 0, 0]) is None
    assert auc([], []) is None


def test_auc_bootstrap_interval_contains_the_point_estimate_and_narrows_with_more_data():
    from scoring import auc, auc_interval

    small = ([1, 2, 3, 4, 5, 6], [0, 1, 0, 1, 0, 1])
    big = (small[0] * 20, small[1] * 20)

    lo_s, hi_s = auc_interval(*small, resamples=500, seed=1)
    lo_b, hi_b = auc_interval(*big, resamples=500, seed=1)

    assert lo_s <= auc(*small) <= hi_s and lo_b <= auc(*big) <= hi_b
    assert (hi_b - lo_b) < (hi_s - lo_s)


def test_threshold_maximises_youden_j_and_flags_at_or_above_it():
    from scoring import best_threshold

    scores = [1, 2, 3, 10, 11, 12]
    labels = [0, 0, 0, 1, 1, 1]

    assert best_threshold(scores, labels) == 10


def test_threshold_is_none_without_both_classes():
    from scoring import best_threshold

    assert best_threshold([1, 2], [1, 1]) is None


def test_flag_quality_reports_precision_recall_and_the_share_flagged():
    from scoring import flag_quality

    result = flag_quality([1, 5, 6, 2], [0, 1, 0, 1], threshold=5)

    assert result == {"flagged": 0.5, "precision": 0.5, "recall": 0.5, "base_rate": 0.5}


def test_leave_one_repo_out_trains_on_the_other_repos_and_scores_the_held_out_one():
    from scoring import leave_one_repo_out

    rows = ([{"repo": "a", "x": v, "y": int(v >= 5)} for v in (1, 2, 8, 9)]
            + [{"repo": "b", "x": v, "y": int(v >= 5)} for v in (2, 3, 7, 9)]
            + [{"repo": "c", "x": v, "y": int(v >= 5)} for v in (1, 4, 6, 8)])

    folds = leave_one_repo_out(rows, lambda r: r["x"], lambda r: r["y"])

    assert {f["held_out"] for f in folds} == {"a", "b", "c"}
    assert all(f["auc"] == 1.0 for f in folds)            # the signal is real and shared, so the held-out AUC is perfect
    assert all(6 <= f["threshold"] <= 7 for f in folds)   # the smallest score separating the OTHER two repos, never the held-out one


def test_leave_one_repo_out_skips_a_repo_with_one_class_only():
    from scoring import leave_one_repo_out

    rows = [{"repo": "a", "x": 1, "y": 0}, {"repo": "a", "x": 2, "y": 0},
            {"repo": "b", "x": 1, "y": 0}, {"repo": "b", "x": 9, "y": 1}, {"repo": "c", "x": 2, "y": 0}, {"repo": "c", "x": 8, "y": 1}]

    folds = leave_one_repo_out(rows, lambda r: r["x"], lambda r: r["y"])

    assert {f["held_out"] for f in folds} == {"b", "c"}

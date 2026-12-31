"""The retrieval gate names the questions behind an MRR change (#2188)."""

import importlib.util
from pathlib import Path

_SCORE = Path(__file__).resolve().parents[2] / "benchmarks" / "retrieval-regression" / "score.py"
_spec = importlib.util.spec_from_file_location("retrieval_score", _SCORE)
score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score)


def _row(qid, ranked, truth=("a.ts",)):
    return {"id": qid, "ground_truth_files": list(truth), "ranked_files": ranked}


def test_questions_that_lost_or_gained_rank_are_named():
    before = [_row("q1", ["a.ts"]), _row("q2", ["x", "y", "a.ts"]), _row("q3", ["x", "a.ts"]), _row("q4", ["a.ts"])]
    after = [_row("q1", ["x"]), _row("q2", ["x", "y", "z", "a.ts"]), _row("q3", ["a.ts"]), _row("q4", ["a.ts"])]
    assert score.compare_ranks(before, after) == [
        "2 worse, 1 better",
        "  WORSE q1: a.ts (rank 1 -> not returned)",
        "  WORSE q2: a.ts (rank 3 -> rank 4)",
        "  better q3: a.ts (rank 2 -> rank 1)",
    ]


def test_a_question_present_on_only_one_side_is_reported():
    lines = score.compare_ranks([_row("old", ["a.ts"])], [_row("new", ["a.ts"])])
    assert "  only in baseline: old" in lines and "  only in this run: new" in lines


def test_rows_round_trip(tmp_path):
    rows = [_row("q1", ["a.ts"]), _row("q2", [])]
    path = tmp_path / "r.jsonl"
    score.write_ranks(path, rows)
    assert score.read_ranks(path) == rows

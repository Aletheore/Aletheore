"""Scoring for the change-impact benchmark: set precision and recall, ground truth from a commit, and averages."""

from collections.abc import Callable, Iterable


def score(predicted: set[str], truth: set[str]) -> dict:
    """Precision is undefined (None) for an empty prediction and recall is undefined for empty truth; an empty
    prediction against real truth is zero recall, not a missing row."""
    hits = len(predicted & truth)
    return {"size": len(predicted), "hits": hits,
            "precision": hits / len(predicted) if predicted else None,
            "recall": (hits / len(truth) if predicted else 0.0) if truth else None}


def ground_truth(changes: Iterable[tuple[str, str]], seed_file: str, is_source: Callable[[str], bool],
                 is_test: Callable[[str], bool]) -> tuple[set[str], set[str]]:
    """(other source files, test files) the commit modified. `changes` is git's name-status pairs. Only files that exist
    at the parent under the same name count (status M): an added or renamed file cannot be named by a prediction made
    from the parent, and a deleted one is not an edit."""
    files: set[str] = set()
    tests: set[str] = set()
    for status, path in changes:
        if status != "M" or path == seed_file or not is_source(path):
            continue
        (tests if is_test(path) else files).add(path)
    return files, tests


def aggregate(rows: list[dict]) -> dict:
    """Macro averages over trials. Precision averages the trials that predicted something; recall and hit rate average the
    trials that had something to find; an empty prediction counts as zero recall."""
    def mean(values: list[float]) -> float | None:
        return sum(values) / len(values) if values else None

    with_truth = [r for r in rows if r["recall"] is not None]
    return {"n": len(rows),
            "precision": mean([r["precision"] for r in rows if r["precision"] is not None]),
            "recall": mean([r["recall"] for r in with_truth]),
            "hit_rate": mean([1.0 if r["hits"] > 0 else 0.0 for r in with_truth]),
            "empty_rate": mean([1.0 if r["size"] == 0 else 0.0 for r in rows]),
            "mean_size": mean([float(r["size"]) for r in rows])}

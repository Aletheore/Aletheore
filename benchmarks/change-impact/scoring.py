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


# ---- calibration statistics ----

def auc(scores: list[float], labels: list[int]) -> float | None:
    """The chance a randomly chosen positive outranks a randomly chosen negative; a tie counts as half. None without both classes."""
    positives = [s for s, y in zip(scores, labels) if y]
    negatives = [s for s, y in zip(scores, labels) if not y]
    if not positives or not negatives:
        return None
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in positives for n in negatives)
    return wins / (len(positives) * len(negatives))


def auc_interval(scores: list[float], labels: list[int], resamples: int = 1000, seed: int = 0, level: float = 0.95) -> tuple[float, float] | None:
    """A percentile bootstrap interval for `auc`, resampling rows."""
    import random

    rng = random.Random(seed)  # nosec B311 - a seeded bootstrap for a reproducible interval, not a security use
    rows = list(zip(scores, labels))
    values = []
    for _ in range(resamples):
        sample = [rng.choice(rows) for _ in rows]
        value = auc([s for s, _ in sample], [y for _, y in sample])
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    tail = (1 - level) / 2
    return values[int(tail * len(values))], values[min(len(values) - 1, int((1 - tail) * len(values)))]


def best_threshold(scores: list[float], labels: list[int]) -> float | None:
    """The smallest score, flagging "score >= threshold", that maximises Youden's J (true-positive rate minus false-positive rate)."""
    positives = sum(1 for y in labels if y)
    negatives = len(labels) - positives
    if not positives or not negatives:
        return None
    best, best_j = None, -2.0
    for threshold in sorted(set(scores)):
        true_positive = sum(1 for s, y in zip(scores, labels) if y and s >= threshold)
        false_positive = sum(1 for s, y in zip(scores, labels) if not y and s >= threshold)
        j = true_positive / positives - false_positive / negatives
        if j > best_j:
            best, best_j = threshold, j
    return best


def flag_quality(scores: list[float], labels: list[int], threshold: float) -> dict:
    flagged = [(s, y) for s, y in zip(scores, labels) if s >= threshold]
    positives = sum(1 for y in labels if y)
    hits = sum(1 for _s, y in flagged if y)
    n = len(labels)
    return {"flagged": len(flagged) / n if n else None, "precision": hits / len(flagged) if flagged else None,
            "recall": hits / positives if positives else None, "base_rate": positives / n if n else None}


def leave_one_repo_out(rows: list[dict], score_of: Callable[[dict], float], label_of: Callable[[dict], int]) -> list[dict]:
    """For each repository: fit the threshold on the others, then score the held-out one. A fold needs both classes in the training
    repos and in the held-out repo; others are skipped, not guessed."""
    folds = []
    for held_out in sorted({r["repo"] for r in rows}):
        train = [r for r in rows if r["repo"] != held_out]
        test = [r for r in rows if r["repo"] == held_out]
        threshold = best_threshold([score_of(r) for r in train], [label_of(r) for r in train])
        value = auc([score_of(r) for r in test], [label_of(r) for r in test])
        if threshold is None or value is None:
            continue
        quality = flag_quality([score_of(r) for r in test], [label_of(r) for r in test], threshold)
        folds.append({"held_out": held_out, "n_train": len(train), "n_test": len(test), "threshold": threshold, "auc": value, **quality})
    return folds

import difflib
import random
from unittest.mock import patch

import pytest

from aletheore.fuzzy import close_matches

ALPHABET = "abcde/._-"


def _random_word(rng: random.Random, low: int = 1, high: int = 14) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(low, high)))


@pytest.mark.parametrize("seed", range(40))
def test_close_matches_returns_exactly_what_difflib_returns(seed):
    rng = random.Random(seed)
    candidates = [_random_word(rng) for _ in range(rng.randint(0, 60))]
    candidates += rng.sample(candidates, k=min(5, len(candidates)))  # duplicates, which difflib keeps
    word = rng.choice([_random_word(rng), *candidates]) if candidates else _random_word(rng)
    n = rng.choice([1, 2, 3, 5])
    cutoff = rng.choice([0.0, 0.3, 0.5, 0.6, 0.8])
    assert close_matches(word, candidates, n=n, cutoff=cutoff) == difflib.get_close_matches(word, candidates, n=n, cutoff=cutoff)


def test_close_matches_keeps_difflib_tie_order():
    # Equal scores are ordered by the string itself, largest first (difflib's tuple ordering).
    candidates = ["ab", "ac", "ad", "ae"]
    assert close_matches("a", candidates, n=3, cutoff=0.0) == difflib.get_close_matches("a", candidates, n=3, cutoff=0.0)


def test_close_matches_rejects_a_non_positive_n_like_difflib():
    with pytest.raises(ValueError):
        close_matches("a", ["a"], n=0)


def test_close_matches_skips_the_expensive_comparison_once_three_strong_matches_are_held():
    # 20,000 module-like paths: difflib scores every one that passes its cheap filters; once three near-identical
    # paths are held, a candidate whose cheap upper bound is lower cannot enter the result and is not scored.
    rng = random.Random(5)
    paths = [f"mod{rng.randrange(900)}/src/main/java/org/demo/m{i}/Thing{i}.java" for i in range(20000)]
    target = paths[0]
    ordered = [paths[0], paths[0] + "x", paths[0] + "y", *paths[1:]]
    real = difflib.SequenceMatcher.ratio
    calls = {"ours": 0, "difflib": 0}

    def counting(key):
        def wrapper(self):
            calls[key] += 1
            return real(self)

        return wrapper

    with patch.object(difflib.SequenceMatcher, "ratio", counting("difflib")):
        expected = difflib.get_close_matches(target, ordered, n=3)
    with patch.object(difflib.SequenceMatcher, "ratio", counting("ours")):
        got = close_matches(target, ordered, n=3)
    assert got == expected
    assert calls["ours"] < calls["difflib"] / 4, calls

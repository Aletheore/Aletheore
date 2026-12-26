"""`difflib.get_close_matches` with the same answer, found faster on long candidate lists.

difflib scores every candidate that passes its two cheap upper-bound checks against the fixed cutoff. A "did you mean"
over every module path of a 24,000-file repository therefore scored about 33,000 pairs and took 11 seconds. Here, once
`n` matches are held, the cutoff rises to the weakest of them: a candidate whose cheap upper bound is below that cannot
displace anything, so it is not scored. Ties are kept (the bound is compared strictly), and the held matches use the same
(score, string) ordering as difflib's own `heapq.nlargest`, so the result is identical."""
from __future__ import annotations

import heapq
from collections.abc import Iterable
from difflib import SequenceMatcher


def close_matches(word: str, possibilities: Iterable[str], n: int = 3, cutoff: float = 0.6) -> list[str]:
    if not n > 0:
        raise ValueError(f"n must be > 0: {n!r}")
    if not 0.0 <= cutoff <= 1.0:
        raise ValueError(f"cutoff must be in [0.0, 1.0]: {cutoff!r}")
    matcher = SequenceMatcher()
    matcher.set_seq2(word)
    held: list[tuple[float, str]] = []  # min-heap of the n best (score, candidate) so far
    floor = cutoff
    for candidate in possibilities:
        matcher.set_seq1(candidate)
        if matcher.real_quick_ratio() < floor or matcher.quick_ratio() < floor:
            continue
        score = matcher.ratio()
        if score < cutoff:
            continue
        if len(held) < n:
            heapq.heappush(held, (score, candidate))
        else:
            heapq.heappushpop(held, (score, candidate))
        if len(held) == n:
            floor = max(cutoff, held[0][0])
    return [candidate for _, candidate in sorted(held, reverse=True)]

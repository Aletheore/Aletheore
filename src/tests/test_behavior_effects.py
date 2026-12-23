"""The effect samples are complete and valid. Finding the effects in them is tested by the effects layer (part 2)."""
import importlib.util
import json
from pathlib import Path

import pytest

from tests.behavior.constructs import LANGUAGES
from tests.behavior.effects import ABSENT_KINDS, DIR, KINDS, kind_of, missing_pairs, rows
from tests.behavior.score import score

FILES = sorted(p.relative_to(DIR).as_posix() for p in DIR.rglob("*.*"))


def test_every_language_and_kind_has_a_sample_or_a_reason():
    assert missing_pairs() == []


def test_every_kind_has_a_lookalike():
    have = {(r.language, r.kind) for r in rows() if not r.expected}
    assert [(lang, k) for lang in LANGUAGES for k in KINDS if (lang, k) not in ABSENT_KINDS and (lang, k) not in have] == []


@pytest.mark.parametrize("file", FILES)
def test_the_sample_parses(file):
    from aletheore.function_facts.engine import extract_file
    from aletheore.function_facts.spec import spec_for

    assert extract_file(file, (DIR / file).read_bytes(), spec_for(file)).partial is False


@pytest.mark.skipif(importlib.util.find_spec("aletheore.behavior") is None, reason="the effects layer is built in part 2")
@pytest.mark.parametrize("file", FILES)
def test_effects_are_found_and_lookalikes_are_not(file):
    from aletheore.behavior.effects import effects_of_file

    kind = kind_of(DIR / file)
    got = {(e.line, e.operation, e.target) for e in effects_of_file(DIR, file) if e.kind == kind}
    assert got == {(r.line, r.operation, r.target) for r in rows() if r.file == file and r.expected}


def _row(line, operation="write", target="orders", language="go"):
    return {"repo": "r", "language": language, "file": "a.go", "line": line, "kind": "db", "operation": operation, "target": target}


def test_the_scorer_counts_right_reported_labelled_and_found():
    labels = [_row(1), _row(10), _row(20), _row(30)]
    reported = [_row(1), _row(12), _row(20, operation="read")]
    assert score(reported, labels) == {"go": {"reported": 3, "right": 2, "labelled": 4, "found": 2}}


def test_the_scorer_does_not_count_one_label_twice():
    assert score([_row(1), _row(2)], [_row(1)])["go"] == {"reported": 2, "right": 1, "labelled": 1, "found": 1}


def test_the_scorer_checks_the_target_only_when_the_label_has_one():
    assert score([_row(1, target="carts")], [_row(1)])["go"]["right"] == 0
    assert score([_row(1, target="carts")], [_row(1, target="")])["go"]["right"] == 1


def test_two_pinned_repositories_per_language():
    repos = json.loads((Path(__file__).parent / "behavior" / "labelled" / "repos.json").read_text(encoding="utf-8"))
    assert sorted((r["language"], r["kind"]) for r in repos) == sorted((lang, k) for lang in LANGUAGES for k in ("service", "library"))
    assert all(len(r["commit"]) == 40 for r in repos)

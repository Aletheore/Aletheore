import importlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "answer-quality"
CORPUS_ENV = "ALETHEORE_ANSWER_QUALITY_CORPUS"


_BENCH_MODULES = ("score", "build_packs", "validate_questions", "prepare", "run_arm", "make_judging", "digest_prototype", "pack_recall")


def _forget_bench_modules():
    # Other benchmarks also have a top-level `score` module (benchmarks/otel-map): whichever test imported its
    # own first left it in sys.modules, so the other one got the wrong module under xdist.
    for name in _BENCH_MODULES:
        sys.modules.pop(name, None)


@pytest.fixture(scope="module")
def bench():
    _forget_bench_modules()
    sys.path.insert(0, str(BENCH))
    try:
        yield importlib.import_module("score"), importlib.import_module("build_packs")
    finally:
        sys.path.remove(str(BENCH))
        _forget_bench_modules()


def _questions(include_unverified=True):
    qs = []
    for f in sorted((BENCH / "questions").glob("realworld-*.json")):
        qs += json.load(open(f))
    return qs if include_unverified else [q for q in qs if q["verified"]]


LANGUAGE_SETS = {"kotlin", "go", "rust", "csharp", "php", "ruby", "swift", "c", "cpp"}
ORIGINAL_UNVERIFIED = {"spring-18", "spring-20", "exr-04", "exr-20", "exr-11", "exr-14", "fastapi-15", "fastapi-16"}


def test_question_sets_have_the_expected_shape():
    qs = _questions()
    assert len(qs) >= 64 and len({q["id"] for q in qs}) == len(qs)
    for q in qs:
        assert {"id", "kind", "difficulty", "question", "gold_facts", "files_needed", "repo", "verified"} <= set(q)
        assert q["kind"] in {"route", "behavior", "data", "impact", "navigation", "cross"}
        assert q["gold_facts"] and all(g["fact"] and g["evidence"] for g in q["gold_facts"])
    assert ORIGINAL_UNVERIFIED <= {q["id"] for q in qs if not q["verified"]}


def test_every_language_has_a_question_set():
    # the three original apps cover Python, Java and TypeScript; one set for each of the other nine languages
    qs = _questions()
    for lang in LANGUAGE_SETS:
        mine = [q for q in qs if q["id"].startswith(lang + "-")]
        assert len(mine) >= 20, f"{lang}: {len(mine)} questions"
        assert len({q["kind"] for q in mine}) >= 3, lang
        assert len({q["difficulty"] for q in mine}) >= 2, lang
        assert all(q["repo"] == "rw-" + lang for q in mine)
        assert sum(q["verified"] for q in mine) >= 15, f"{lang}: too few verified questions"


def test_question_pointers_resolve():
    corpus = os.environ.get(CORPUS_ENV)
    roots = [Path(x) for x in (corpus or "").split(os.pathsep) if x and Path(x).is_dir()]
    if not roots:
        pytest.skip(f"set {CORPUS_ENV} to one or more corpus directories joined by '{os.pathsep}' (see the benchmark README)")
    _forget_bench_modules()
    sys.path.insert(0, str(BENCH))
    try:
        vq = importlib.import_module("validate_questions")
        prep = importlib.import_module("prepare")
    finally:
        sys.path.remove(str(BENCH))
    bad, checked = [], 0
    for q in _questions():
        sub = prep.corpus_dir(q["repo"])
        # the express and react set points into rw-express/ and rw-react/ under the corpus directory itself
        base = next((r / sub if sub else r for r in roots if (r / (sub or "rw-express")).is_dir()), None)
        if base is None:
            continue                                  # none of the given corpora holds this set: it is checked where it is present
        checked += 1
        for g in q["gold_facts"]:
            err = vq.check_pointer(base, g["evidence"])
            if err:
                bad.append((q["id"], g["evidence"], err))
    assert checked and not bad, bad[:10]


def test_score_unblinds_and_aggregates(bench, tmp_path: Path):
    score, _ = bench
    qdir = tmp_path / "q"
    qdir.mkdir()
    (qdir / "realworld-x.json").write_text(json.dumps([{"id": "fastapi-01", "kind": "route"}, {"id": "fastapi-02", "kind": "behavior"}]))
    judged = tmp_path / "judged"
    judged.mkdir()
    (judged / "fastapi_judged.json").write_text(json.dumps([
        {"id": "fastapi-01", "judgments": {"S1": {"facts": ["yes", "no"], "wrong_claims": 0, "useful": 2},
                                           "S2": {"facts": ["yes", "yes"], "wrong_claims": 1, "useful": 3}}},
        {"id": "fastapi-02", "judgments": {"S1": {"facts": ["partial"], "wrong_claims": 0, "useful": 1},
                                           "S2": {"facts": ["no"], "wrong_claims": 2, "useful": 0}}},
    ]))
    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"fastapi": {"fastapi-01|S1": "facts", "fastapi-01|S2": "evidence",
                                                "fastapi-02|S1": "evidence", "fastapi-02|S2": "facts"}}))
    out = score.summarize(judged, mapping, qdir)
    # facts: [yes, no] = 0.5 on the route question and [no] = 0 on the behavior one
    assert out["overall"]["facts"]["coverage"] == 0.25 and out["overall"]["facts"]["answers_with_wrong"] == 0.5
    # evidence: [yes, yes] = 1.0 and [partial] = 0.5
    assert out["overall"]["evidence"]["coverage"] == 0.75
    assert out["by_kind"]["evidence"]["behavior"]["coverage"] == 0.5


def test_pack_builders_floor_and_facts_need_no_model(bench, tmp_path: Path):
    _, bp = bench
    q = {"id": "fastapi-01", "question": "What does handler do?", "repo": "rw-fastapi", "kind": "behavior"}
    assert "No evidence" in bp.build(q, "floor", tmp_path)
    assert bp.ARMS == ("floor", "evidence", "source", "digest", "facts", "repowise")
    assert len(bp.load_questions(verified_only=False)) >= 64 + 9 * 20 and len(bp.load_questions()) >= 56 + 9 * 15

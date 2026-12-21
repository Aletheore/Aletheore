"""The endpoint metadata benchmark as a regression gate: every fixture's route metadata is scored against its planted truth.

The floors in benchmarks/endpoint-metadata/floors.json hold precision at 1.0 (the scanner makes no claim the source does not
support) and recall at or just under what the scanner reaches. See benchmarks/endpoint-metadata/README.md."""
import importlib.util
import json
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "endpoint-metadata"
pytestmark = pytest.mark.skipif(not (BENCH / "score.py").exists(), reason="benchmarks/ is not part of an installed package")


def _load():
    spec = importlib.util.spec_from_file_location("endpoint_metadata_score", BENCH / "score.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def score():
    return _load()


@pytest.fixture(scope="module")
def report(score):
    return score.score_all()


def test_truth_files_are_well_formed():
    fixtures = sorted(d for d in (BENCH / "fixtures").iterdir() if d.is_dir())
    assert len(fixtures) >= 15
    for directory in fixtures:
        truth = json.loads((directory / "truth.json").read_text())
        assert truth["framework"] and truth["routes"], directory.name
        keys = set()
        for route in truth["routes"]:
            assert set(route) >= {"method", "path", "auth", "middleware", "status_codes", "request_type", "response_type"}, (directory.name, route)
            assert route["auth"] in (None, True, False)
            if route["auth"] is not None:
                assert route.get("auth_kind") in ("framework", "named"), (directory.name, route)
            key = (route["method"], route["path"])
            assert key not in keys, (directory.name, key)
            keys.add(key)


def test_every_planted_route_is_found(report):
    missing = {name: r["missing_routes"] for name, r in report["fixtures"].items() if r["missing_routes"]}
    assert not missing


def test_metadata_meets_the_floors(score, report):
    floors = json.loads((BENCH / "floors.json").read_text())
    assert score.check(report, floors) == []


@pytest.mark.parametrize("field", ["auth", "middleware", "status_codes", "request_type", "response_type"])
def test_no_field_makes_a_claim_the_source_does_not_support(report, field):
    total = report["total"][field]
    assert total["wrong"] == 0 and total["fp"] == 0, total


def test_normalisers_agree_with_the_truth_conventions(score):
    assert score.norm_middleware("passport.authenticate('jwt', { session: false })") == "passport.authenticate"
    assert score.norm_path("/api/items/:id") == score.norm_path("/items/{item_id}") == "/items/{}"
    assert score.types_match("list<item>", "list") and not score.types_match("item", "order")

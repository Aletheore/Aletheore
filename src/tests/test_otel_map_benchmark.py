"""Re-scores the committed benchmarks/otel-map data (real OTLP traces from instrumented sample apps, with the framework's
own dispatch as ground truth) so a regression in the span mapper fails CI without running any of the apps."""
import importlib
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "otel-map"
pytestmark = pytest.mark.skipif(not (BENCH / "data").is_dir(), reason="benchmarks/otel-map is not part of this checkout")


@pytest.fixture(scope="module")
def scored():
    sys.path.insert(0, str(BENCH))
    try:
        score = importlib.import_module("score")
        feature = importlib.import_module("mappers.trace_evidence")
        baseline = importlib.import_module("mappers.baseline")
        apps = sorted(p.name for p in (BENCH / "data").iterdir() if (p / "truth.json").exists())
        yield {
            "apps": apps,
            "feature": {a: score.score_app(a, feature)["tally"] for a in apps},
            "baseline": {a: score.score_app(a, baseline)["tally"] for a in apps},
        }
    finally:
        sys.path.remove(str(BENCH))
        for name in ("score", "mappers", "mappers.trace_evidence", "mappers.baseline"):
            sys.modules.pop(name, None)


def _totals(by_app):
    return {k: sum(t[k] for t in by_app.values()) for k in ("requests", "mapped", "wrong", "missed_mapper_gap")}


def test_benchmark_data_covers_many_frameworks(scored):
    assert len(scored["apps"]) >= 12


def test_wrong_mappings_stay_under_two_percent_of_mapped(scored):
    t = _totals(scored["feature"])
    assert t["mapped"] > 400
    assert t["wrong"] / t["mapped"] < 0.02, {a: s["wrong"] for a, s in scored["feature"].items() if s["wrong"]}


def test_no_single_framework_exceeds_the_bound(scored):
    for app, t in scored["feature"].items():
        assert t["wrong"] <= 0.02 * max(t["mapped"], 1), app


def test_mapper_is_better_than_the_exact_match_baseline(scored):
    feature, baseline = _totals(scored["feature"]), _totals(scored["baseline"])
    assert feature["wrong"] < baseline["wrong"]
    assert feature["mapped"] - feature["wrong"] > baseline["mapped"] - baseline["wrong"]

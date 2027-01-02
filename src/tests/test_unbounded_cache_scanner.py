from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.unbounded_cache_scanner import _analyze, check_unbounded_caches


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep"


def _annotated_lines(path: Path, annotation: str) -> set[int]:
    return {
        number
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if annotation in line
    }


def test_native_unbounded_cache_checks_match_existing_python_js_and_ts_fixtures():
    assert ("unbounded_caches", check_unbounded_caches) in _SCANNERS
    for name in (
        "python-unbounded-lru-cache.py",
        "unbounded-cache/javascript.js",
        "unbounded-cache/typescript.ts",
    ):
        fixture = FIXTURES / name
        findings, reason = _analyze(fixture, name)
        assert reason is None, (name, reason)
        assert {item["line"] for item in findings} == _annotated_lines(fixture, "ruleid:"), name
        assert not ({item["line"] for item in findings} & _annotated_lines(fixture, "ok:")), name


def test_unbounded_cache_findings_deduplicate_with_semgrep():
    native = {
        "tool": "aletheore_unbounded_cache",
        "rule_id": "python-unbounded-lru-cache",
        "path": "cache.py",
        "line": 4,
        "category": "performance",
        "confidence": "HIGH",
    }
    findings = _deduplicate_native_rule_candidates([{**native, "tool": "semgrep"}, native])
    assert len(findings) == 1
    assert findings[0]["tool"] == "aletheore_unbounded_cache"
    assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"

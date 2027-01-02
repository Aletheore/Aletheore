from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.swallowed_exception_scanner import _analyze, check_swallowed_exceptions


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep"


def _annotated_lines(path: Path, annotation: str) -> set[int]:
    return {
        number
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if annotation in line
    }


def test_native_scanner_matches_existing_swallowed_exception_fixtures():
    assert ("swallowed_exceptions", check_swallowed_exceptions) in _SCANNERS
    fixture_names = (
        "python-swallowed-exception.py",
        "javascript-swallowed-exception.js",
        "typescript-swallowed-exception.ts",
        "java-swallowed-exception.java",
        "csharp-swallowed-exception.cs",
    )
    for name in fixture_names:
        fixture = FIXTURES / name
        findings, reason = _analyze(fixture, name)
        assert reason is None, (name, reason)
        assert {finding["line"] for finding in findings} == _annotated_lines(fixture, "ruleid:"), name
        assert not ({finding["line"] for finding in findings} & _annotated_lines(fixture, "ok:")), name
        if name.startswith(("python-", "java-")):
            assert all(finding.get("hint") is True for finding in findings)


def test_scanner_skips_malformed_source_and_keeps_other_files(tmp_path):
    (tmp_path / "broken.py").write_text("def bad(:\n", encoding="utf-8")
    (tmp_path / "good.py").write_text("try:\n    work()\nexcept Exception:\n    pass\n", encoding="utf-8")
    result = check_swallowed_exceptions(tmp_path)
    assert [(item["path"], item["line"]) for item in result["findings"]] == [("good.py", 1)]
    assert result["tools_skipped"] == ["broken.py: Python source could not be parsed (SyntaxError)"]


def test_native_swallowed_exception_finding_is_primary_over_semgrep():
    native = {
        "tool": "aletheore_swallowed_exception",
        "rule_id": "python-swallowed-exception",
        "path": "client.py",
        "line": 7,
        "category": "correctness",
        "confidence": "MEDIUM",
    }
    findings = _deduplicate_native_rule_candidates([{**native, "tool": "semgrep"}, native])
    assert len(findings) == 1
    assert findings[0]["tool"] == "aletheore_swallowed_exception"
    assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"

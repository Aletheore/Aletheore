from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.xml_entity_scanner import _analyze, check_xml_entity_settings


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep"


def _annotated_lines(path: Path, annotation: str) -> set[int]:
    return {
        number
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if annotation in line
    }


def _expected_positive_lines(path: Path) -> set[int]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return _annotated_lines(path, "ruleid:") | {
        number + 1
        for number, line in enumerate(lines, 1)
        if "ruleid-next-line:" in line
    }


def test_native_xml_entity_scanner_matches_all_supported_rule_fixtures():
    assert ("xml_entity_settings", check_xml_entity_settings) in _SCANNERS
    fixture_names = (
        "python-xml-external-entities-enabled.py",
        "java-xml-entity-expansion-enabled.java",
        "kotlin-xml-entity-expansion-enabled.kt",
        "csharp-xml-entity-expansion-enabled.cs",
        "php-xml-entity-expansion-enabled.php",
        "ruby-xml-entity-expansion-enabled.rb",
        "javascript-xml-entity-expansion-enabled.js",
        "javascript-xml-entity-expansion-enabled.ts",
        "xml-xxe/swift.swift",
    )
    for name in fixture_names:
        fixture = FIXTURES / name
        findings, reason = _analyze(fixture, name)
        assert reason is None, (name, reason)
        assert {item["line"] for item in findings} == _expected_positive_lines(fixture), name
        assert not ({item["line"] for item in findings} & _annotated_lines(fixture, "ok:")), name


def test_native_xml_entity_finding_is_primary_when_semgrep_reports_same_rule():
    native = {
        "tool": "aletheore_xml_entity",
        "rule_id": "java-xml-entity-expansion-enabled",
        "path": "Parser.java",
        "line": 8,
        "category": "security",
        "cwe": ["CWE-611"],
        "confidence": "HIGH",
        "severity": "warning",
    }
    findings = _deduplicate_native_rule_candidates([{**native, "tool": "semgrep"}, native])
    assert len(findings) == 1
    assert findings[0]["tool"] == "aletheore_xml_entity"
    assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"

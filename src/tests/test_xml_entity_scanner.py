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
    return _annotated_lines(path, "ruleid:") | _annotated_lines(path, "native-hit:") | {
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
        "xml-xxe/libxml2.c",
        "xml-xxe/libxml2.cpp",
        "go-xml-external-entities-enabled.go",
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


def test_go_helium_xxe_configuration_is_a_low_confidence_hint():
    fixture = FIXTURES / "go-xml-external-entities-enabled.go"
    findings, reason = _analyze(fixture, fixture.name)

    assert reason is None
    assert [finding["line"] for finding in findings] == [10, 12, 23, 24, 25, 26, 37, 47, 52]
    assert all(finding["rule_id"] == "go-xml-external-entities-enabled" for finding in findings)
    assert all(finding["confidence"] == "LOW" for finding in findings)
    assert all(finding["severity"] == "info" for finding in findings)


def test_java_external_access_protocols_are_reported_but_empty_values_are_safe(tmp_path):
    path = tmp_path / "ParserConfig.java"
    path.write_text(
        "class ParserConfig {\n"
        "  void configure(DocumentBuilderFactory factory, String protocols) {\n"
        '    factory.setAttribute(javax.xml.XMLConstants.ACCESS_EXTERNAL_DTD, "all");\n'
        '    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "file,http");\n'
        '    factory.setAttribute("http://javax.xml.XMLConstants/property/accessExternalDTD", "file");\n'
        '    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "");\n'
        '    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "");\n'
        "    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, protocols);\n"
        '    String allowed = "all";\n'
        "    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, allowed);\n"
        '    allowed = "";\n'
        "    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, allowed);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, reason = _analyze(path, path.name)

    assert reason is None
    assert [finding["line"] for finding in findings] == [3, 4, 5, 10]
    assert all(finding["rule_id"] == "java-xml-entity-expansion-enabled" for finding in findings)


def test_kotlin_external_access_protocols_are_reported_but_empty_values_are_safe(tmp_path):
    path = tmp_path / "ParserConfig.kt"
    path.write_text(
        "class ParserConfig {\n"
        "  fun configure(factory: DocumentBuilderFactory) {\n"
        '    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "all")\n'
        '    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "file")\n'
        '    factory.setAttribute("http://javax.xml.XMLConstants/property/accessExternalDTD", "file")\n'
        '    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, "")\n'
        '    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, "")\n'
        '    var allowed = "all"\n'
        '    factory.setAttribute(XMLConstants.ACCESS_EXTERNAL_DTD, allowed)\n'
        '    allowed = ""\n'
        '    factory.setProperty(XMLConstants.ACCESS_EXTERNAL_SCHEMA, allowed)\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    findings, reason = _analyze(path, path.name)

    assert reason is None
    assert [finding["line"] for finding in findings] == [3, 4, 5, 9]
    assert all(finding["rule_id"] == "kotlin-xml-entity-expansion-enabled" for finding in findings)


def test_ruby_unsafe_nokogiri_options_require_parser_use_and_track_local_overwrites(tmp_path):
    path = tmp_path / "parser.rb"
    path.write_text(
        "options = Nokogiri::XML::ParseOptions::NOENT\n"
        "doc = Nokogiri::XML(xml, nil, nil, options)\n"
        "options = Nokogiri::XML::ParseOptions::NOENT\n"
        "options = Nokogiri::XML::ParseOptions::STRICT\n"
        "safe = Nokogiri::XML(xml, nil, nil, options)\n"
        "unused = Nokogiri::XML::ParseOptions::DTDLOAD\n"
        "safe = Nokogiri::XML(xml, nil, nil, Nokogiri::XML::ParseOptions::STRICT)\n",
        encoding="utf-8",
    )

    findings, reason = _analyze(path, path.name)

    assert reason is None
    assert [finding["line"] for finding in findings] == [2]

from pathlib import Path

from aletheore.static_analysis import _SCANNERS, _deduplicate_native_rule_candidates
from aletheore.static_analysis.saml_config_scanner import _analyze, check_saml_security_settings


FIXTURES = Path(__file__).parent / "fixtures" / "semgrep" / "saml"


def _marked_lines(path: Path, marker: str) -> set[int]:
    lines = path.read_text(encoding="utf-8").splitlines()
    found = set()
    for number, line in enumerate(lines, 1):
        if f"ruleid: {marker}" in line:
            found.add(number)
        if f"ruleid-next-line: {marker}" in line and number < len(lines):
            found.add(number + 1)
    return found


def test_native_saml_scanner_matches_unsafe_fixtures_and_keeps_safe_controls_quiet():
    assert ("saml_security_settings", check_saml_security_settings) in _SCANNERS
    fixtures = (
        ("unsafe.py", "python-saml-strict-validation-disabled", "safe.py"),
        ("unsafe-variable.py", "python-saml-strict-validation-disabled", None),
        ("unsafe.php", "php-saml-strict-validation-disabled", "safe.php"),
        ("unsafe-ruby.rb", "ruby-saml-soft-signature-validation", "safe-ruby.rb"),
        ("unsafe.java", "java-saml-signature-validation-disabled", "safe.java"),
        ("unsafe.kt", "java-saml-signature-validation-disabled", "safe.kt"),
        ("unsafe.js", "javascript-saml-inresponse-to-disabled", "safe.js"),
        ("unsafe.ts", "javascript-saml-inresponse-to-disabled", "safe.ts"),
    )
    for unsafe_name, rule_id, safe_name in fixtures:
        unsafe = FIXTURES / unsafe_name
        findings, reason = _analyze(unsafe, unsafe_name)
        assert reason is None, (unsafe_name, reason)
        assert {item["line"] for item in findings} == _marked_lines(unsafe, rule_id), unsafe_name
        if safe_name:
            safe = FIXTURES / safe_name
            safe_findings, safe_reason = _analyze(safe, safe_name)
            assert safe_reason is None, (safe_name, safe_reason)
            assert not safe_findings, safe_name


def test_native_saml_candidate_is_primary_when_semgrep_reports_same_site():
    native = {
        "tool": "aletheore_saml",
        "rule_id": "java-saml-signature-validation-disabled",
        "path": "SamlConfig.java",
        "line": 3,
        "category": "security",
        "cwe": ["CWE-347"],
        "confidence": "MEDIUM",
        "severity": "info",
    }
    findings = _deduplicate_native_rule_candidates([{**native, "tool": "semgrep"}, native])
    assert len(findings) == 1
    assert findings[0]["tool"] == "aletheore_saml"
    assert findings[0]["corroborating_evidence"][0]["tool"] == "semgrep"


def test_php_saml_alias_tracking_stops_after_configuration_overwrite(tmp_path):
    source = tmp_path / "saml.php"
    source.write_text(
        "<?php\n"
        "$settings = new OneLogin_Saml2_Settings(['strict' => false]);\n"
        "$alias = $settings;\n"
        "$settings = ['strict' => true];\n"
        "new OneLogin_Saml2_Auth($settings);\n"
        "new OneLogin_Saml2_Auth($alias);\n",
        encoding="utf-8",
    )
    findings, reason = _analyze(source, source.name)
    assert reason is None
    assert [item["line"] for item in findings] == [2, 6]


def test_python_saml_config_alias_tracking_stops_after_overwrite(tmp_path):
    source = tmp_path / "saml.py"
    source.write_text(
        "settings = {'strict': False}\n"
        "auth = OneLogin_Saml2_Settings(settings)\n"
        "settings = {'strict': True}\n"
        "safe = OneLogin_Saml2_Settings(settings)\n",
        encoding="utf-8",
    )
    findings, reason = _analyze(source, source.name)
    assert reason is None
    assert [item["line"] for item in findings] == [2]


def test_python_saml_config_aliases_do_not_cross_function_scopes(tmp_path):
    source = tmp_path / "saml.py"
    source.write_text(
        "def helper():\n"
        "    settings = {'strict': False}\n"
        "    return settings\n"
        "OneLogin_Saml2_Settings(settings)\n"
        "def vulnerable():\n"
        "    settings = {'strict': False}\n"
        "    OneLogin_Saml2_Settings(settings)\n",
        encoding="utf-8",
    )
    findings, reason = _analyze(source, source.name)
    assert reason is None
    assert [item["line"] for item in findings] == [7]

from pathlib import Path

import aletheore.static_analysis as static_analysis
from aletheore.static_analysis import _SCANNERS
from aletheore.static_analysis.configured_weak_hash_scanner import (
    _parse_properties,
    check_configured_weak_hashes,
)


def _write_project(root: Path, *, config_name: str = "digest.properties") -> Path:
    resource = root / "src/main/resources" / config_name
    source = root / "src/main/java/DigestCheck.java"
    resource.parent.mkdir(parents=True, exist_ok=True)
    source.parent.mkdir(parents=True, exist_ok=True)
    resource.write_text("weak=MD5\nsafe=SHA-256\n", encoding="utf-8")
    source.write_text(
        "import java.security.MessageDigest;\n"
        "import java.util.Properties;\n"
        "class DigestCheck {\n"
        "  void check() throws Exception {\n"
        "    Properties props = new Properties();\n"
        f'    props.load(getClass().getClassLoader().getResourceAsStream("{config_name}"));\n'
        '    String weak = props.getProperty("weak", "SHA-512");\n'
        "    MessageDigest bad = MessageDigest.getInstance(weak);\n"
        '    String safe = props.getProperty("safe", "MD5");\n'
        "    MessageDigest good = MessageDigest.getInstance(safe);\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    return source


def test_bundled_properties_are_followed_to_java_message_digest_sink(tmp_path):
    source = _write_project(tmp_path)
    assert ("configured_weak_hashes", check_configured_weak_hashes) in _SCANNERS

    result = check_configured_weak_hashes(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["rule_id"] == "java-configured-weak-message-digest"
    assert finding["category"] == "security"
    assert finding["cwe"] == ["CWE-328"]
    assert finding["confidence"] == "MEDIUM"
    assert finding["path"] == source.relative_to(tmp_path).as_posix()
    assert finding["evidence"]["source"] == {
        "path": "src/main/resources/digest.properties",
        "line": 1,
        "property": "weak",
        "value": "MD5",
    }
    assert finding["evidence"]["sink"]["line"] == 8


def test_configured_hash_candidate_flows_through_static_analysis_result(tmp_path, monkeypatch):
    _write_project(tmp_path)
    monkeypatch.setattr(
        static_analysis,
        "_SCANNERS",
        (("configured_weak_hashes", check_configured_weak_hashes),),
    )
    monkeypatch.setattr(static_analysis, "_OPTIONAL_SCANNERS", ())

    result = static_analysis.check_static_analysis(tmp_path)

    matches = [item for item in result["findings"] if item["rule_id"] == "java-configured-weak-message-digest"]
    assert len(matches) == 1
    assert matches[0]["cwe"] == ["CWE-328"]


def test_same_properties_value_with_safe_override_stays_quiet(tmp_path):
    source = _write_project(tmp_path)
    text = source.read_text(encoding="utf-8")
    text = text.replace(
        '    String weak = props.getProperty("weak", "SHA-512");\n',
        '    props.setProperty("weak", "SHA-256");\n'
        '    String weak = props.getProperty("weak", "SHA-512");\n',
    )
    source.write_text(text, encoding="utf-8")

    assert check_configured_weak_hashes(tmp_path)["findings"] == []


def test_conditional_safe_override_does_not_hide_the_weak_path(tmp_path):
    source = _write_project(tmp_path)
    text = source.read_text(encoding="utf-8")
    text = text.replace(
        '    String weak = props.getProperty("weak", "SHA-512");\n',
        '    if (System.nanoTime() > 0) props.setProperty("weak", "SHA-256");\n'
        '    String weak = props.getProperty("weak", "SHA-512");\n',
    )
    source.write_text(text, encoding="utf-8")

    findings = check_configured_weak_hashes(tmp_path)["findings"]

    assert len(findings) == 1
    assert findings[0]["evidence"]["source"]["value"] == "MD5"


def test_properties_passed_to_an_unknown_helper_are_not_proven(tmp_path):
    source = _write_project(tmp_path)
    text = source.read_text(encoding="utf-8")
    text = text.replace(
        '    String weak = props.getProperty("weak", "SHA-512");\n',
        "    adjust(props);\n"
        '    String weak = props.getProperty("weak", "SHA-512");\n',
    )
    source.write_text(text, encoding="utf-8")

    assert check_configured_weak_hashes(tmp_path)["findings"] == []


def test_duplicate_classpath_resource_names_are_not_guessed(tmp_path):
    _write_project(tmp_path)
    duplicate = tmp_path / "src/test/resources/digest.properties"
    duplicate.parent.mkdir(parents=True)
    duplicate.write_text("weak=MD5\nsafe=SHA-256\n", encoding="utf-8")

    assert check_configured_weak_hashes(tmp_path)["findings"] == []


def test_java_properties_continuations_and_escaped_values_are_parsed():
    values = _parse_properties(b"weak=MD\\\n  5\nsafe=SHA\\u002d256\n")

    assert values["weak"] == ("MD5", 1)
    assert values["safe"] == ("SHA-256", 3)

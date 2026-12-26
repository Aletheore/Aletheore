from pathlib import Path

from aletheore.static_analysis.crlf_regex_scanner import check_crlf_sensitive_regexes


def test_native_crlf_regex_scanner_matches_existing_python_javascript_and_go_sites(tmp_path):
    fixtures = Path(__file__).parent / "fixtures" / "semgrep" / "crlf-sensitive"
    for name in ("python.py", "javascript.js", "go.go"):
        (tmp_path / name).write_bytes((fixtures / name).read_bytes())
    (tmp_path / "component.ts").write_text("const pattern = /^name=.*$/m;\n", encoding="utf-8")

    result = check_crlf_sensitive_regexes(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        ("python.py", 3),
        ("javascript.js", 1),
        ("go.go", 5),
        ("component.ts", 1),
    }


def test_native_crlf_regex_scanner_keeps_escaped_dollars_character_classes_and_non_multiline_quiet(tmp_path):
    (tmp_path / "controls.py").write_text(
        """import re
escaped = re.compile(r"^name=\\$", re.MULTILINE)
class_dollar = re.compile(r"^[$]name", re.MULTILINE)
not_multiline = re.compile(r"^name=.*$", re.DOTALL)
portable = re.compile(r"^name=.*\\r?$", re.MULTILINE)
""",
        encoding="utf-8",
    )
    (tmp_path / "controls.js").write_text(
        "const escaped = /^name=\\$/m;\nconst klass = /^[$]name/m;\nconst portable = /^x\\r?$/m;\n",
        encoding="utf-8",
    )

    result = check_crlf_sensitive_regexes(tmp_path)

    assert result["findings"] == []


def test_native_crlf_regex_scanner_follows_python_import_aliases(tmp_path):
    (tmp_path / "alias.py").write_text(
        "import re as regex\npattern = regex.compile(r'^name=.*$', flags=regex.M)\n", encoding="utf-8"
    )

    result = check_crlf_sensitive_regexes(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [("alias.py", 2)]

from pathlib import Path

from aletheore.static_analysis.parse_recursion_scanner import check_parse_recursion


def _scan(tmp_path: Path, source: str):
    (tmp_path / "reader.py").write_text(source, encoding="utf-8")
    return check_parse_recursion(tmp_path)


def test_parser_error_handler_that_omits_recursion_error_is_reported(tmp_path):
    result = _scan(tmp_path, '''
import json as codec

def read(raw):
    try:
        value = codec.loads(raw)
        return walk(value)
    except (ValueError, TypeError):
        return None
''')

    finding, = result["findings"]
    assert finding["tool"] == "aletheore_parse_recursion"
    assert finding["rule_id"] == "python-parse-missing-recursionerror"
    assert finding["line"] == 5
    assert finding["category"] == "reliability"
    assert finding["hint"] is True
    assert result["tools_skipped"] == []


def test_directly_imported_yaml_parser_is_reported(tmp_path):
    result = _scan(tmp_path, '''
from yaml import safe_load as parse_yaml

def read(raw):
    try:
        return parse_yaml(raw)
    except yaml.YAMLError:
        return None
''')

    assert [(item["line"], item["rule_id"]) for item in result["findings"]] == [
        (5, "python-parse-missing-recursionerror")
    ]


def test_recursion_error_and_broad_exception_handlers_are_safe_controls(tmp_path):
    result = _scan(tmp_path, '''
import json

def explicit(raw):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None

def broad(raw):
    try:
        return json.loads(raw)
    except Exception:
        return None
''')

    assert result["findings"] == []


def test_unrelated_handlers_and_deferred_parser_bodies_are_not_reported(tmp_path):
    result = _scan(tmp_path, '''
import json

def unrelated(raw):
    try:
        return json.loads(raw)
    except OSError:
        return None

def deferred(raw):
    try:
        def parse_later():
            return json.loads(raw)
    except ValueError:
        return None
    return parse_later()
''')

    assert result["findings"] == []


def test_invalid_python_is_reported_as_skipped(tmp_path):
    (tmp_path / "broken.py").write_text("try:\n    json.loads(\n", encoding="utf-8")

    result = check_parse_recursion(tmp_path)

    assert result["findings"] == []
    assert result["tools_skipped"] == [
        "broken.py: Python source could not be parsed (SyntaxError)"
    ]


def test_native_parser_recursion_matches_the_existing_semgrep_fixture(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "semgrep" / "python-parse-missing-recursionerror.py"
    target = tmp_path / fixture.name
    target.write_bytes(fixture.read_bytes())

    result = check_parse_recursion(tmp_path)

    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        (target.name, line) for line in (5, 21, 29, 37, 45, 53, 61)
    }
    assert result["tools_skipped"] == []


def test_native_parser_recursion_scans_source_larger_than_two_megabytes(tmp_path):
    (tmp_path / "large.py").write_text(
        "#" + ("x" * 2_000_001) + "\nimport json\ntry:\n    json.loads(raw)\nexcept ValueError:\n    pass\n",
        encoding="utf-8",
    )

    result = check_parse_recursion(tmp_path)

    finding, = result["findings"]
    assert finding["path"] == "large.py"
    assert finding["line"] == 3
    assert result["tools_skipped"] == []

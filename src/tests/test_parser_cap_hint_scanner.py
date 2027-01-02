import pytest

from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION
from aletheore.static_analysis import parser_cap_hint_scanner
from aletheore.static_analysis.duplicate_code_scanner import find_duplicate_code_blocks
from aletheore.static_analysis.lock_order_scanner import find_lock_order_inversions
from aletheore.static_analysis.parser_cap_hint_scanner import find_sibling_parser_cap_gaps


_CAP_GAP_SAMPLES = {
    ".py": "def parse_json(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n"
    "def parse_yaml(data):\n    return yaml.safe_load(data)\n",
    ".js": "function parseJSON(data, depth) { if (depth >= MAX_DEPTH) return null; }\n"
    "function parseYAML(data) { return yaml.load(data); }\n",
    ".ts": "function parseJSON(data: string, depth: number) { if (depth >= MAX_DEPTH) return null; }\n"
    "function parseYAML(data: string) { return yaml.load(data); }\n",
    ".go": "func parseJSON(data []byte, depth int) { if depth >= maxDepth { return } }\n"
    "func parseYAML(data []byte) { yaml.Unmarshal(data, nil) }\n",
    ".rs": "fn parse_json(data: &str, depth: usize) { if depth >= MAX_DEPTH { return; } }\n"
    "fn parse_yaml(data: &str) { yaml::from_str(data); }\n",
    ".java": "class Parser { Object parseJson(String data, int depth) { if (depth >= MAX_DEPTH) return null; }\n"
    "Object parseYaml(String data) { return yaml.load(data); } }\n",
    ".kt": "fun parseJson(data: String, depth: Int): Any? { if (depth >= MAX_DEPTH) return null; return parseJson(data, depth + 1) }\n"
    "fun parseYaml(data: String): Any? { return yaml.load(data) }\n",
    ".cs": "class Parser { object ParseJson(string data, int depth) { if (depth >= MAX_DEPTH) return null; }\n"
    "object ParseYaml(string data) { return Yaml.Load(data); } }\n",
    ".rb": "def parse_json(data, depth)\n  return nil if depth >= MAX_DEPTH\nend\n"
    "def parse_yaml(data)\n  YAML.load(data)\nend\n",
    ".php": "<?php\nfunction parse_json($data, $depth) { if ($depth >= MAX_DEPTH) return null; }\n"
    "function parse_yaml($data) { return yaml_parse($data); }\n",
    ".c": "void parse_json(int depth) { if (depth >= MAX_DEPTH) return; }\n"
    "void parse_yaml(void) { yaml_parse(); }\n",
    ".cpp": "void parse_json(int depth) { if (depth >= MAX_DEPTH) return; }\n"
    "void parse_yaml() { yaml_parse(); }\n",
    ".swift": "func parse_json(_ data: String, depth: Int) { if depth >= MAX_DEPTH { return } }\n"
    "func parse_yaml(_ data: String) { YAMLDecoder().decode(data) }\n",
}


def test_parser_cap_fixtures_cover_all_supported_languages():
    assert {LANGUAGE_BY_EXTENSION[extension][0] for extension in _CAP_GAP_SAMPLES} == {
        "c", "cpp", "csharp", "go", "java", "javascript", "kotlin", "php", "python",
        "ruby", "rust", "swift", "typescript",
    }


@pytest.mark.parametrize("extension", sorted(_CAP_GAP_SAMPLES))
def test_reports_uncapped_sibling_parser_as_a_hint(tmp_path, extension):
    (tmp_path / f"parser{extension}").write_text(_CAP_GAP_SAMPLES[extension])

    result = find_sibling_parser_cap_gaps(tmp_path)

    assert len(result["findings"]) == 1
    finding = result["findings"][0]
    assert finding["tool"] == "semantic_hints"
    assert finding["rule_id"] == "sibling-parser-cap-gap"
    assert finding["severity"] == "minor"
    assert finding["hint"] is True
    assert "parse_yaml" in finding["message"].lower()
    assert "parse_json" in finding["message"].lower()


def test_fully_capped_siblings_are_clean(tmp_path):
    (tmp_path / "parser.py").write_text(
        "def parse_json(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n"
        "def parse_yaml(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n"
    )

    assert find_sibling_parser_cap_gaps(tmp_path)["findings"] == []


def test_parser_cap_scan_includes_source_beyond_previous_two_megabyte_limit(tmp_path):
    source = tmp_path / "parser.py"
    source.write_text(
        "def parse_json(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n"
        + "# " + ("large parser source padding " * 100_000) + "\n"
        + "def parse_yaml(data):\n    return yaml.safe_load(data)\n",
        encoding="utf-8",
    )
    assert source.stat().st_size > 2 * 1024 * 1024

    result = find_sibling_parser_cap_gaps(tmp_path)

    assert len(result["findings"]) == 1
    assert "parse_yaml" in result["findings"][0]["message"].lower()
    assert result["tools_skipped"] == []


def test_scanners_keep_typescript_and_tsx_grammars_separate(tmp_path):
    (tmp_path / "a.ts").write_text('export const label: string = "site";\n', encoding="utf-8")
    (tmp_path / "b.tsx").write_text(
        'export function Panel() { return <div>ok</div>; }\n', encoding="utf-8",
    )

    results = (
        find_duplicate_code_blocks(tmp_path),
        find_lock_order_inversions(tmp_path),
        find_sibling_parser_cap_gaps(tmp_path),
    )

    for result in results:
        assert not any("b.tsx" in item for item in result["tools_skipped"]), result


def test_parser_cap_cache_reuses_unchanged_file_and_invalidates_changed_content(tmp_path, monkeypatch):
    (tmp_path / ".aletheore").mkdir()
    source = tmp_path / "parser.py"
    source.write_text(_CAP_GAP_SAMPLES[".py"], encoding="utf-8")
    original = parser_cap_hint_scanner._analyze_file
    analyzed = []

    def counting_analyze(path, relative):
        analyzed.append(relative)
        return original(path, relative)

    monkeypatch.setattr(parser_cap_hint_scanner, "_analyze_file", counting_analyze)
    first = find_sibling_parser_cap_gaps(tmp_path)
    assert len(first["findings"]) == 1
    assert analyzed == ["parser.py"]

    analyzed.clear()
    second = find_sibling_parser_cap_gaps(tmp_path)
    assert len(second["findings"]) == 1
    assert analyzed == []

    source.write_text(
        "def parse_json(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n"
        "def parse_yaml(data, depth=0):\n    if depth >= MAX_DEPTH: return None\n",
        encoding="utf-8",
    )
    third = find_sibling_parser_cap_gaps(tmp_path)
    assert third["findings"] == []
    assert analyzed == ["parser.py"]

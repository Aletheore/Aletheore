import pytest

from aletheore.static_analysis.duplicate_code_scanner import find_duplicate_code_blocks


_CASES = [
    ("python", "py", "def copy_a(value):\n    result = value\n    if result < 0:\n        result = 0\n    for index in range(4):\n        result += index\n    if result > 100:\n        result = 100\n    return result\n"),
    ("javascript", "js", "function copy_a(value) {\n let result = value;\n if (result < 0) { result = 0; }\n for (let index = 0; index < 4; index++) { result += index; }\n if (result > 100) { result = 100; }\n return result;\n}\n"),
    ("typescript", "ts", "function copy_a(value: number): number {\n let result = value;\n if (result < 0) { result = 0; }\n for (let index = 0; index < 4; index++) { result += index; }\n if (result > 100) { result = 100; }\n return result;\n}\n"),
    ("go", "go", "package sample\nfunc copyA(value int) int {\n result := value\n if result < 0 { result = 0 }\n for index := 0; index < 4; index++ { result += index }\n if result > 100 { result = 100 }\n return result\n}\n"),
    ("rust", "rs", "fn copy_a(value: i32) -> i32 {\n let mut result = value;\n if result < 0 { result = 0; }\n for index in 0..4 { result += index; }\n if result > 100 { result = 100; }\n result\n}\n"),
    ("java", "java", "class Sample {\n int copyA(int value) {\n  int result = value;\n  if (result < 0) { result = 0; }\n  for (int index = 0; index < 4; index++) { result += index; }\n  if (result > 100) { result = 100; }\n  return result;\n }\n}\n"),
    ("kotlin", "kt", "fun copyA(value: Int): Int {\n var result = value\n if (result < 0) { result = 0 }\n for (index in 0..3) { result += index }\n if (result > 100) { result = 100 }\n return result\n}\n"),
    ("ruby", "rb", "def copy_a(value)\n  result = value\n  result = 0 if result < 0\n  (0...4).each { |index| result += index }\n  result = 100 if result > 100\n  return result\nend\n"),
    ("php", "php", "<?php\nfunction copy_a($value) {\n $result = $value;\n if ($result < 0) { $result = 0; }\n for ($index = 0; $index < 4; $index++) { $result += $index; }\n if ($result > 100) { $result = 100; }\n return $result;\n}\n"),
    ("c", "c", "int copy_a(int value) {\n int result = value;\n if (result < 0) { result = 0; }\n for (int index = 0; index < 4; index++) { result += index; }\n if (result > 100) { result = 100; }\n return result;\n}\n"),
    ("cpp", "cpp", "int copy_a(int value) {\n int result = value;\n if (result < 0) { result = 0; }\n for (int index = 0; index < 4; index++) { result += index; }\n if (result > 100) { result = 100; }\n return result;\n}\n"),
    ("csharp", "cs", "class Sample {\n int CopyA(int value) {\n  int result = value;\n  if (result < 0) { result = 0; }\n  for (int index = 0; index < 4; index++) { result += index; }\n  if (result > 100) { result = 100; }\n  return result;\n }\n}\n"),
    ("swift", "swift", "func copyA(_ value: Int) -> Int {\n var result = value\n if result < 0 { result = 0 }\n for index in 0..<4 { result += index }\n if result > 100 { result = 100 }\n return result\n}\n"),
]


@pytest.mark.parametrize(("language", "extension", "source"), _CASES)
def test_finds_exact_copied_function_bodies_in_every_supported_language(tmp_path, language, extension, source):
    left = tmp_path / f"left.{extension}"
    right = tmp_path / f"right.{extension}"
    left.write_text(source, encoding="utf-8")
    right.write_text(source.replace("copy_a", "copy_b").replace("copyA", "copyB").replace("CopyA", "CopyB"), encoding="utf-8")

    result = find_duplicate_code_blocks(tmp_path)

    assert language in result["languages_checked"]
    assert len(result["findings"]) == 1, result
    assert result["findings"][0]["rule_id"] == "repeated-code-block"
    assert result["findings"][0]["hint"] is True


def test_ignores_comments_and_whitespace_and_requires_exact_block_tokens(tmp_path):
    first = "def copy_a(value):\n    result = value\n    if result < 0:\n        result = 0\n    for index in range(4):\n        result += index\n    if result > 100:\n        result = 100\n    return result\n"
    second = first.replace("copy_a", "copy_b").replace("result = value", "result=value")
    third = second.replace("range(4)", "range(5)")
    (tmp_path / "one.py").write_text(first, encoding="utf-8")
    (tmp_path / "two.py").write_text(second + "\n# copied explanation\n", encoding="utf-8")
    (tmp_path / "three.py").write_text(third, encoding="utf-8")

    assert [(item["path"], item["line"]) for item in find_duplicate_code_blocks(tmp_path)["findings"]] == [
        ("two.py", 2)
    ]


def test_finds_a_copied_block_inside_different_larger_functions(tmp_path):
    shared = (
        "    if total < 0:\n"
        "        total = 0\n"
        "    for index in range(4):\n"
        "        total += index\n"
        "    if total > 100:\n"
        "        total = 100\n"
    )
    (tmp_path / "left.py").write_text(
        "def left(value):\n    total = value + 1\n" + shared + "    return total\n", encoding="utf-8"
    )
    (tmp_path / "right.py").write_text(
        "def right(value):\n    total = value * 2\n" + shared + "    return total + 1\n", encoding="utf-8"
    )

    findings = find_duplicate_code_blocks(tmp_path)["findings"]

    assert len(findings) == 1, findings
    assert findings[0]["path"] == "right.py"
    assert findings[0]["line"] == 3


def test_does_not_report_short_common_bodies_or_single_occurrences(tmp_path):
    (tmp_path / "one.py").write_text("def value():\n    return 1\n", encoding="utf-8")

    assert find_duplicate_code_blocks(tmp_path)["findings"] == []


def test_duplicate_code_scan_maps_sources_beyond_previous_two_megabyte_cap(tmp_path, monkeypatch):
    body = (
        "def copy_a(value):\n"
        "    result = value\n"
        "    if result < 0:\n        result = 0\n"
        "    for index in range(4):\n        result += index\n"
        "    if result > 100:\n        result = 100\n"
        "    return result\n"
    )
    padding = "# " + ("large duplicate source padding " * 100_000) + "\n"
    left = tmp_path / "left.py"
    right = tmp_path / "right.py"
    left.write_text(padding + body, encoding="utf-8")
    right.write_text(padding + body.replace("copy_a", "copy_b"), encoding="utf-8")
    assert left.stat().st_size > 2 * 1024 * 1024
    assert right.stat().st_size > 2 * 1024 * 1024

    def reject_whole_file_read(_path):
        raise AssertionError("duplicate scanner must parse mapped source, not copy the whole file")

    monkeypatch.setattr(type(left), "read_bytes", reject_whole_file_read)

    result = find_duplicate_code_blocks(tmp_path)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "repeated-code-block"


def test_duplicate_code_scan_reports_mapping_races_as_skipped(tmp_path, monkeypatch):
    import aletheore.static_analysis.duplicate_code_scanner as scanner

    source = tmp_path / "changing.py"
    source.write_text("def f():\n    return 1\n", encoding="utf-8")

    def source_changed(_path):
        raise ValueError("file was truncated before mapping")

    monkeypatch.setattr(scanner, "_mapped_source", source_changed)

    result = find_duplicate_code_blocks(tmp_path)

    assert result["findings"] == []
    assert any("changing.py" in reason and "changed" in reason for reason in result["tools_skipped"])

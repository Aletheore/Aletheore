from aletheore.static_analysis.kotlin_recursion_filter import filter_proven_kotlin_overload_recursion


def _finding(path, line=2):
    return {
        "check_id": "local.kotlin-unbounded-recursion",
        "path": str(path),
        "start": {"line": line, "col": 1},
    }


def test_kotlin_recursion_filter_drops_only_exact_overload_calls(tmp_path):
    source = tmp_path / "Example.kt"
    source.write_text(
        "class Example {\n"
        "  fun walk(value: String): String { return walk(value, 0) }\n"
        "  fun walk(value: String, index: Int): String { return value + index }\n"
        "}\n"
    )
    overload = _finding(source, 2)

    assert filter_proven_kotlin_overload_recursion([overload], tmp_path) == []


def test_kotlin_recursion_filter_keeps_real_recursion(tmp_path):
    source = tmp_path / "Example.kt"
    source.write_text(
        "fun walk(value: Int): Int {\n"
        "  return if (value <= 0) 0 else walk(value - 1)\n"
        "}\n"
    )
    recursive = _finding(source, 1)

    assert filter_proven_kotlin_overload_recursion([recursive], tmp_path) == [recursive]


def test_kotlin_recursion_filter_fails_open_when_a_same_name_call_is_unresolved(tmp_path):
    source = tmp_path / "Example.kt"
    source.write_text(
        "fun walk(value: Int): Int {\n"
        "  return walk(value - 1) + dynamic(value)\n"
        "}\n"
    )
    finding = _finding(source, 1)

    assert filter_proven_kotlin_overload_recursion([finding], tmp_path) == [finding]


def test_kotlin_recursion_filter_fails_open_on_parse_errors(tmp_path):
    source = tmp_path / "Example.kt"
    source.write_text("fun walk(value: Int): Int { return walk( }\n")
    finding = _finding(source, 1)

    assert filter_proven_kotlin_overload_recursion([finding], tmp_path) == [finding]

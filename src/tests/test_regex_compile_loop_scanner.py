from aletheore.static_analysis.regex_compile_loop_scanner import check_regex_compiled_in_loops
import aletheore.static_analysis as static_analysis_module


def test_native_regex_compile_loop_scanner_finds_dynamic_python_and_javascript_patterns(tmp_path):
    (tmp_path / "regexes.py").write_text(
        "import re\n"
        "def compile_patterns(patterns):\n"
        "    for pattern in patterns:\n"
        "        re.compile(pattern)\n"
        "        re.compile('fixed')\n"
        "        def deferred():\n"
        "            re.compile(pattern)\n",
        encoding="utf-8",
    )
    (tmp_path / "regexes.ts").write_text(
        "function compilePatterns(patterns: string[]) {\n"
        "  for (const pattern of patterns) {\n"
        "    new RegExp(pattern);\n"
        "    new RegExp('fixed');\n"
        "    new RegExp(`${pattern}`);\n"
        "  }\n}\n",
        encoding="utf-8",
    )

    result = check_regex_compiled_in_loops(tmp_path)

    assert result["tools_skipped"] == []
    assert {(item["path"], item["line"]) for item in result["findings"]} == {
        ("regexes.py", 4),
        ("regexes.ts", 3),
        ("regexes.ts", 5),
    }


def test_native_regex_compile_loop_scanner_stays_quiet_for_literal_or_outside_loop(tmp_path):
    (tmp_path / "safe.py").write_text(
        "import re\n"
        "def compile_patterns(patterns):\n"
        "    re.compile('fixed')\n"
        "    for pattern in patterns:\n"
        "        use(pattern)\n",
        encoding="utf-8",
    )
    (tmp_path / "safe.js").write_text(
        "for (const pattern of patterns) {\n"
        "  new RegExp('fixed');\n"
        "}\nconst outside = new RegExp(pattern);\n",
        encoding="utf-8",
    )

    assert check_regex_compiled_in_loops(tmp_path)["findings"] == []


def test_native_regex_compile_loop_finding_uses_same_semgrep_rule_identity():
    from aletheore.static_analysis import _deduplicate_native_rule_candidates

    native = {
        "tool": "aletheore_regex_compile_loop", "rule_id": "python-regex-compile-in-loop",
        "path": "regexes.py", "line": 4, "category": "performance", "confidence": "MEDIUM",
    }
    semgrep = {
        "tool": "semgrep", "rule_id": "python-regex-compile-in-loop",
        "path": "regexes.py", "line": 4, "category": "performance", "confidence": "MEDIUM",
    }

    finding, = _deduplicate_native_rule_candidates([semgrep, native])

    assert finding["tool"] == "aletheore_regex_compile_loop"
    assert finding["corroborating_evidence"][0]["tool"] == "semgrep"


def test_native_regex_compile_loop_scanner_is_wired_into_scan_orchestration(tmp_path, monkeypatch):
    (tmp_path / "worker.py").write_text(
        "import re\nfor pattern in patterns:\n    re.compile(pattern)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        static_analysis_module,
        "_SCANNERS",
        (("regex_compile_loops", check_regex_compiled_in_loops),),
    )
    monkeypatch.setattr(static_analysis_module, "_OPTIONAL_SCANNERS", ())

    result = static_analysis_module.check_static_analysis(tmp_path)

    assert result["tools_run"] == ["regex_compile_loops"]
    finding, = result["findings"]
    assert finding["tool"] == "aletheore_regex_compile_loop"
    assert finding["line"] == 3

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import aletheore.static_analysis.language_tools as scanner
from aletheore.scanner.graph import LANGUAGE_BY_EXTENSION


def test_checker_matrix_covers_every_supported_source_language(tmp_path):
    supported = {language for language, _grammar in LANGUAGE_BY_EXTENSION.values()}
    assert supported <= set(scanner._EXTENSIONS_BY_LANGUAGE)
    for language in supported:
        source = tmp_path / ("fixture" + next(iter(scanner._EXTENSIONS_BY_LANGUAGE[language])))
        commands = scanner._commands(language, [source], tmp_path)
        assert commands, language
        command_text = " ".join(" ".join(argv) for _label, argv, _env in commands)
        assert "npm run" not in command_text
        assert "cargo clippy" not in command_text
        assert "dotnet build" not in command_text
    rust_commands = scanner._commands("rust", [tmp_path / "main.rs"], tmp_path)
    assert "clippy-driver" in " ".join(arg for _label, argv, _env in rust_commands for arg in argv)
    go_commands = scanner._go_directory_commands([tmp_path / "main.go"])
    assert {label for label, _argv, _env, _cwd in go_commands} == {"go vet", "staticcheck"}
    assert all(env["GOPROXY"] == "off" for _label, _argv, env, _cwd in go_commands)


def test_dotnet_version_sort_uses_numeric_components():
    assert scanner._numeric_version(Path("10.0.100")) > scanner._numeric_version(Path("9.0.400"))


def test_language_tool_scan_passes_files_above_the_old_per_file_limit(tmp_path):
    large_source = tmp_path / "large.py"
    large_source.write_text("# large source fixture\n" + ("x = 1\n" * 400_000), encoding="utf-8")

    calls = []

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        result = MagicMock()
        result.returncode = 0
        result.stdout = "[]"
        result.stderr = ""
        return result

    with patch.object(scanner.shutil, "which", side_effect=lambda name: f"/tools/{name}"), patch.object(
        scanner.subprocess, "run", side_effect=fake_run
    ):
        result = scanner.check_language_tools(tmp_path)

    assert result["checked"] is True
    assert len(calls) == 2
    assert all(str(large_source) in argv for argv in calls)
    assert not result.get("tools_skipped")


def test_language_tool_scan_reports_repository_inventory_limits(tmp_path):
    for index in range(scanner._MAX_FILES + 1):
        (tmp_path / f"module_{index:04}.py").write_text("x = 1\n", encoding="utf-8")

    def fake_run(_argv, **_kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = "[]"
        result.stderr = ""
        return result

    with patch.object(scanner.shutil, "which", side_effect=lambda name: f"/tools/{name}"), patch.object(
        scanner.subprocess, "run", side_effect=fake_run
    ):
        result = scanner.check_language_tools(tmp_path)

    assert result["checked"] is True
    assert any("inventory limit of 500 source files reached" in item for item in result["tools_skipped"])


def test_source_inventory_reports_byte_budget_skips_and_keeps_later_small_files(tmp_path):
    oversized = tmp_path / "a_over_budget.py"
    oversized.write_bytes(b"x" * (scanner._MAX_TOTAL_SOURCE_BYTES + 1))
    small = tmp_path / "z_small.py"
    small.write_text("x = 1\n", encoding="utf-8")

    inventory, skipped = scanner._source_inventory(tmp_path)

    assert small in inventory["python"]
    assert oversized not in inventory["python"]
    assert any(
        f"byte budget of {scanner._MAX_TOTAL_SOURCE_BYTES} exceeded" in item for item in skipped
    )


def test_language_tool_scan_reports_source_symlinks_as_skipped(tmp_path):
    target = tmp_path / "outside.py"
    target.write_text("x = 1\n", encoding="utf-8")
    link = tmp_path / "linked.py"
    try:
        link.symlink_to(target)
    except OSError:
        import pytest
        pytest.skip("symlinks are unavailable")

    inventory, skipped = scanner._source_inventory(tmp_path)

    assert target in inventory["python"]
    assert any("linked.py: symlinked source is not passed" in item for item in skipped)


def test_parsers_normalize_mypy_compiler_and_go_vet_diagnostics(tmp_path):
    source = tmp_path / "src" / "main.go"
    source.parent.mkdir()
    source.write_text("package main\n")

    mypy = scanner._parse_diagnostics(f"{source}:4: error: incompatible [assignment]", tmp_path, "mypy")
    assert mypy[0]["path"] == "src/main.go" and mypy[0]["line"] == 4 and mypy[0]["hint"] is True

    compiler = scanner._parse_diagnostics(f"{source}(7,2): warning CS0168: unused variable", tmp_path, "csc")
    assert compiler[0]["severity"] == "minor" and compiler[0]["line"] == 7

    vet = scanner._parse_diagnostics("main.go:9: printf format %d has arg x of wrong type", tmp_path, "go vet", source.parent)
    assert vet[0]["path"] == "src/main.go" and vet[0]["line"] == 9


def test_typescript_java_c_and_swift_diagnostics_keep_locations(tmp_path):
    cases = [
        ("typescript", "src/main.ts(4,2): error TS2322: incompatible type", "src/main.ts", 4),
        ("javac", "src/Main.java:5: error: cannot find symbol", "src/Main.java", 5),
        ("clang", "src/main.c:6:3: warning: unused variable", "src/main.c", 6),
        ("swiftc", "src/main.swift:7:2: error: cannot convert value", "src/main.swift", 7),
    ]
    for tool, output, expected_path, expected_line in cases:
        finding = scanner._parse_diagnostics(output, tmp_path, tool)
        assert len(finding) == 1, tool
        assert finding[0]["path"] == expected_path
        assert finding[0]["line"] == expected_line


def test_json_linter_outputs_keep_file_and_line_for_each_diagnostic(tmp_path):
    source = tmp_path / "main.py"
    source.write_text("value = 1\n")
    ruff_json = json.dumps([{
        "filename": str(source), "location": {"row": 1, "column": 1},
        "code": "F841", "message": "local variable unused",
    }])
    eslint_json = json.dumps([{
        "filePath": str(source), "messages": [{"line": 2, "ruleId": "no-unused-vars", "severity": 2, "message": "unused"}],
    }])
    staticcheck_json = "\n".join(json.dumps(item) for item in [{
        "code": "SA1000", "severity": "error", "location": {
            "file": str(source), "line": 3, "column": 1,
        }, "message": "invalid regular expression",
    }, {
        "code": "SA1019", "severity": "warning", "location": {
            "file": str(source), "line": 4, "column": 2,
        }, "message": "deprecated API",
    }])
    assert scanner._parse_diagnostics(ruff_json, tmp_path, "ruff")[0]["line"] == 1
    assert scanner._parse_diagnostics(eslint_json, tmp_path, "eslint")[0]["line"] == 2
    staticcheck = scanner._parse_diagnostics(staticcheck_json, tmp_path, "staticcheck")
    assert [finding["line"] for finding in staticcheck] == [3, 4]


def test_rubocop_json_and_kotlin_uri_diagnostics_are_normalized(tmp_path):
    ruby_file = tmp_path / "main.rb"
    ruby_file.write_text("x = 1\n", encoding="utf-8")
    rubocop_json = json.dumps({"files": [{
        "path": "main.rb",
        "offenses": [{
            "cop_name": "Lint/UselessAssignment", "severity": "warning",
            "message": "assigned but unused", "location": {"start_line": 8},
        }],
    }]})
    rubocop = scanner._parse_diagnostics(rubocop_json, tmp_path, "rubocop", tmp_path)
    assert rubocop[0]["path"] == "main.rb"
    assert rubocop[0]["rule_id"] == "Lint/UselessAssignment"
    assert rubocop[0]["line"] == 8

    kotlin_file = tmp_path / "Main.kt"
    kotlin_file.write_text("fun main() {}\n", encoding="utf-8")
    kotlin = scanner._parse_diagnostics(
        f"e: {kotlin_file.as_uri()}: (12, 4): error: type mismatch",
        tmp_path, "kotlinc",
    )
    assert kotlin[0]["path"] == "Main.kt" and kotlin[0]["line"] == 12


def test_phpstan_debug_parser_keeps_json_report_after_large_progress_output(tmp_path):
    source = tmp_path / "main.php"
    source.write_text("<?php\n")
    report = json.dumps({
        "totals": {"errors": 0, "file_errors": 1},
        "files": {str(source): {"errors": 1, "messages": [
            {"message": "return type mismatch", "line": 7, "identifier": "return.type"},
        ]}},
        "errors": [],
    })
    output = ("rule progress\n" * 150_000) + report
    findings = scanner._parse_diagnostics(output, tmp_path, "phpstan")
    assert len(findings) == 1
    assert findings[0]["path"] == "main.php"
    assert findings[0]["line"] == 7


def test_language_tool_scan_uses_isolated_generated_config_and_marks_results_advisory(tmp_path):
    source = tmp_path / "main.py"
    source.write_text("def f(value: int) -> str:\n    return value\n")
    calls = []
    isolated_config_text = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        result = MagicMock()
        if argv[0].endswith("mypy"):
            config_path = Path(argv[argv.index("--config-file") + 1])
            isolated_config_text.append(config_path.read_text())
            result.returncode = 1
            result.stdout = f"{source}:2: error: incompatible return value [return-value]\n"
        else:
            result.returncode = 0
            result.stdout = "[]"
        result.stderr = ""
        return result

    with patch.object(scanner.shutil, "which", side_effect=lambda name: f"/tools/{name}"), patch.object(
        scanner.subprocess, "run", side_effect=fake_run
    ):
        result = scanner.check_language_tools(tmp_path)

    assert result["checked"] is True
    assert [finding["tool"] for finding in result["findings"]] == ["language_tools"]
    assert result["findings"][0]["hint"] is True
    assert len(calls) == 2
    assert "follow_imports = skip" in isolated_config_text[0]
    assert "plugins" not in isolated_config_text[0]
    assert all(call[1]["cwd"] != tmp_path for call in calls)


def test_language_tool_scan_reports_missing_checkers_without_findings(tmp_path):
    (tmp_path / "main.rs").write_text("fn main() {}\n")
    with patch.object(scanner.shutil, "which", return_value=None):
        result = scanner.check_language_tools(tmp_path)
    assert result["checked"] is False
    assert "not installed" in result["reason"]
    assert result["findings"] == []


def test_installed_phpstan_reports_a_real_type_error(tmp_path):
    if not scanner.shutil.which("phpstan"):
        import pytest
        pytest.skip("PHPStan is not installed")
    (tmp_path / "main.php").write_text(
        "<?php\nfunction badType(int $value): string { return $value; }\n",
        encoding="utf-8",
    )
    result = scanner.check_language_tools(tmp_path)
    assert result["checked"] is True, result
    assert "php:phpstan" in result["tools_run"]
    assert any(finding["path"] == "main.php" and "return string" in finding["message"] for finding in result["findings"])


def test_installed_rust_compiler_and_clippy_report_a_real_type_error(tmp_path):
    if not scanner.shutil.which("rustc") or not scanner.shutil.which("clippy-driver"):
        import pytest
        pytest.skip("Rust compiler and Clippy are not both installed")
    (tmp_path / "main.rs").write_text(
        'pub fn bad_type() -> i32 { "not an integer" }\n', encoding="utf-8",
    )
    result = scanner.check_language_tools(tmp_path)
    assert result["checked"] is True, result
    assert "rust:rustc" in result["tools_run"]
    assert "rust:clippy" in result["tools_run"]
    assert any(finding["path"] == "main.rs" and finding["severity"] == "major" for finding in result["findings"])


def test_installed_go_vet_reports_a_real_format_error_and_missing_staticcheck_is_named(tmp_path):
    if not scanner.shutil.which("go"):
        import pytest
        pytest.skip("Go is not installed")
    (tmp_path / "main.go").write_text(
        'package main\nimport "fmt"\nfunc bad() { fmt.Printf("%d", "text") }\n',
        encoding="utf-8",
    )
    result = scanner.check_language_tools(tmp_path)
    assert result["checked"] is True, result
    assert "go:go vet" in result["tools_run"]
    assert any(finding["path"] == "main.go" and "format" in finding["message"] for finding in result["findings"])
    if not scanner.shutil.which("staticcheck"):
        assert any(item == "go: staticcheck not installed" for item in result["tools_skipped"])


def test_installed_dotnet_compiler_reports_a_real_type_error(tmp_path):
    if not scanner.shutil.which("dotnet"):
        import pytest
        pytest.skip(".NET SDK is not installed")
    (tmp_path / "Main.cs").write_text(
        "class MainType { static string Bad(int value) => value; }\n", encoding="utf-8",
    )
    result = scanner.check_language_tools(tmp_path)
    assert result["checked"] is True, result
    assert "csharp:csc" in result["tools_run"]
    assert any(
        finding["path"] == "Main.cs" and "convert type" in finding["message"]
        for finding in result["findings"]
    ), result

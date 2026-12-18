import pytest

from aletheore.static_analysis.environment_variable_scanner import check_environment_variables


@pytest.mark.parametrize(
    ("extension", "code"),
    [
        ("py", 'import os\nvalue = os.getenv("ALPHA_KEY")\n'),
        ("js", 'const value = process.env.ALPHA_KEY;\n'),
        ("ts", 'const value = process.env["ALPHA_KEY"];\n'),
        ("go", 'package p\nimport "os"\nfunc f(){ _ = os.Getenv("ALPHA_KEY") }\n'),
        ("rs", 'fn f(){ let _ = std::env::var("ALPHA_KEY"); }\n'),
        ("java", 'class A { void f(){ System.getenv("ALPHA_KEY"); } }\n'),
        ("kt", 'fun f(){ System.getenv("ALPHA_KEY") }\n'),
        ("rb", 'value = ENV["ALPHA_KEY"]\n'),
        ("php", '<?php $value = getenv("ALPHA_KEY");\n'),
        ("c", '#include <stdlib.h>\nint f(){ return getenv("ALPHA_KEY") != 0; }\n'),
        ("cpp", '#include <cstdlib>\nint f(){ return std::getenv("ALPHA_KEY") != 0; }\n'),
        ("cs", 'class A { void F(){ Environment.GetEnvironmentVariable("ALPHA_KEY"); } }\n'),
        ("swift", 'let value = ProcessInfo.processInfo.environment["ALPHA_KEY"]\n'),
    ],
)
def test_environment_reads_are_detected_for_every_supported_language(tmp_path, extension, code):
    (tmp_path / f"source.{extension}").write_text(code, encoding="utf-8")
    result = check_environment_variables(tmp_path)
    findings = [finding for finding in result["findings"] if finding["rule_id"] == "environment-variable-undeclared"]
    assert len(findings) == 1
    assert findings[0]["path"] == f"source.{extension}"
    assert "ALPHA_KEY" in findings[0]["message"]
    assert findings[0]["hint"] is True


def test_environment_declaration_matches_reads_and_unused_example_is_reported(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "settings.py").write_text(
        'import os\nvalue = os.environ.get("USED_KEY")\n', encoding="utf-8"
    )
    (tmp_path / ".env.example").write_text(
        "USED_KEY=replace-me\nUNUSED_KEY=replace-me\n", encoding="utf-8"
    )
    result = check_environment_variables(tmp_path)
    assert not any(finding["rule_id"] == "environment-variable-undeclared" for finding in result["findings"])
    unused = [finding for finding in result["findings"] if finding["rule_id"] == "environment-variable-unused-declaration"]
    assert len(unused) == 1
    assert "UNUSED_KEY" in unused[0]["message"]
    assert unused[0]["path"] == ".env.example"


def test_private_dotenv_does_not_mask_missing_example_declaration(tmp_path):
    (tmp_path / "settings.py").write_text('import os\nvalue = os.getenv("MISSING_KEY")\n', encoding="utf-8")
    (tmp_path / ".env").write_text("MISSING_KEY=private-value\n", encoding="utf-8")
    result = check_environment_variables(tmp_path)
    assert [finding["rule_id"] for finding in result["findings"]] == ["environment-variable-undeclared"]


def test_environment_documentation_can_declare_variables(tmp_path):
    (tmp_path / "README.md").write_text("Set the environment variable `CACHE_HOST` before startup.\n", encoding="utf-8")
    (tmp_path / "main.go").write_text('package main\nimport "os"\nfunc f(){ _ = os.Getenv("CACHE_HOST") }\n', encoding="utf-8")
    assert check_environment_variables(tmp_path)["findings"] == []


def test_deployment_environment_block_declares_reads_without_reporting_other_yaml_keys(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / "compose.yaml").write_text(
        "services:\n"
        "  app:\n"
        "    environment:\n"
        "      CACHE_HOST: ${CACHE_HOST}\n"
        "    labels:\n"
        "      BRANCHES: main\n",
        encoding="utf-8",
    )
    (tmp_path / "server.py").write_text(
        'import os\nvalue = os.getenv("CACHE_HOST")\nother = os.getenv("BRANCHES")\n',
        encoding="utf-8",
    )
    result = check_environment_variables(tmp_path)
    missing = [finding for finding in result["findings"] if finding["rule_id"] == "environment-variable-undeclared"]
    assert len(missing) == 1
    assert "BRANCHES" in missing[0]["message"]


def test_dockerfile_arg_and_env_declarations_cover_reads(tmp_path):
    (tmp_path / "Dockerfile").write_text("ARG API_URL\nENV API_TOKEN=placeholder\n", encoding="utf-8")
    (tmp_path / "Program.cs").write_text(
        'class A { void F(){ Environment.GetEnvironmentVariable("API_URL"); } }\n',
        encoding="utf-8",
    )
    assert check_environment_variables(tmp_path)["findings"] == []


def test_scanner_reports_when_bounded_inventory_skips_files(tmp_path, monkeypatch):
    (tmp_path / ".env.example").write_text("KEY=value\n", encoding="utf-8")
    from aletheore.static_analysis import environment_variable_scanner

    monkeypatch.setattr(environment_variable_scanner, "_MAX_FILE_BYTES", 2)
    result = check_environment_variables(tmp_path)
    assert result["checked"] is True
    assert any("environment scan file limit" in reason for reason in result["tools_skipped"])


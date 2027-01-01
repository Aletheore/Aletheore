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


@pytest.mark.parametrize(
    ("language", "code"),
    [
        ("python", "os.getenv(name)"),
        ("javascript", "process.env[name]"),
        ("typescript", "process.env[name]"),
        ("go", "os.Getenv(name)"),
        ("rust", "std::env::var(name)"),
        ("java", "System.getenv(name)"),
        ("kotlin", "System.getenv(name)"),
        ("ruby", "ENV.fetch(name)"),
        ("php", "getenv($name)"),
        ("c", "getenv(name)"),
        ("cpp", "std::getenv(name)"),
        ("csharp", "Environment.GetEnvironmentVariable(name)"),
        ("swift", "ProcessInfo.processInfo.environment[name]"),
    ],
)
def test_indirect_environment_read_syntax_is_available_for_every_supported_language(language, code):
    from aletheore.static_analysis.environment_variable_scanner import _INDIRECT_READ_PATTERNS

    assert any(pattern.search(code) for pattern in _INDIRECT_READ_PATTERNS[language])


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


def test_environment_read_follows_exact_cross_file_helper_argument(tmp_path):
    (tmp_path / "app.py").write_text(
        "from config import read_setting\n\ndef main():\n    return read_setting('APP_SECRET')\n", encoding="utf-8"
    )
    (tmp_path / "config.py").write_text(
        "import os\ndef read_setting(name):\n    return os.getenv(name)\n", encoding="utf-8"
    )
    result = check_environment_variables(tmp_path)
    missing = [finding for finding in result["findings"] if finding["rule_id"] == "environment-variable-undeclared"]
    assert len(missing) == 1
    assert missing[0]["path"] == "config.py"
    assert "APP_SECRET" in missing[0]["message"]


def test_environment_read_follows_exact_helper_chain_and_matches_declaration(tmp_path):
    (tmp_path / "app.py").write_text(
        "from wrapper import read_setting\ndef main():\n    return read_setting('APP_SECRET')\n", encoding="utf-8"
    )
    (tmp_path / "wrapper.py").write_text(
        "from config import lookup\ndef read_setting(key):\n    return lookup(key)\n", encoding="utf-8"
    )
    (tmp_path / "config.py").write_text(
        "import os\ndef lookup(name):\n    return os.environ.get(name)\n", encoding="utf-8"
    )
    (tmp_path / ".env.example").write_text("APP_SECRET=replace-me\n", encoding="utf-8")
    result = check_environment_variables(tmp_path)
    assert result["findings"] == []


@pytest.mark.parametrize(
    ("files", "sink_path"),
    [
        ({"app.py": 'from config import read_setting\ndef main():\n return read_setting("APP_SECRET")\n',
          "config.py": "import os\ndef read_setting(name):\n return os.getenv(name)\n"}, "config.py"),
        ({"app.js": 'const { readSetting } = require("./config");\nfunction main() { return readSetting("APP_SECRET"); }\n',
          "config.js": "function readSetting(name) { return process.env[name]; }\nmodule.exports = { readSetting };\n"}, "config.js"),
        ({"app.ts": 'import { readSetting } from "./config";\nfunction main() { return readSetting("APP_SECRET"); }\n',
          "config.ts": "export function readSetting(name: string) { return process.env[name]; }\n"}, "config.ts"),
        ({"app.go": 'package app\nfunc main() { readSetting("APP_SECRET") }\n',
          "config.go": 'package app\nimport "os"\nfunc readSetting(name string) string { return os.Getenv(name) }\n'}, "config.go"),
        ({"Cargo.toml": '[package]\nname = "sample"\nversion = "0.1.0"\nedition = "2021"\n',
          "src/lib.rs": 'pub mod config;\npub fn main() { config::read_setting("APP_SECRET"); }\n',
          "src/config.rs": 'pub fn read_setting(name: &str) -> Option<String> { std::env::var(name).ok() }\n'}, "src/config.rs"),
        ({"App.java": 'class App { void main() { Config.readSetting("APP_SECRET"); } }\n',
          "Config.java": 'class Config { static String readSetting(String name) { return System.getenv(name); } }\n'}, "Config.java"),
        ({"App.kt": 'object App { fun main() { Config.readSetting("APP_SECRET") } }\n',
          "Config.kt": 'object Config { fun readSetting(name: String): String? = System.getenv(name) }\n'}, "Config.kt"),
        ({"app.rb": 'require_relative "config"\ndef main\n read_setting("APP_SECRET")\nend\n',
          "config.rb": 'def read_setting(name)\n ENV[name]\nend\n'}, "config.rb"),
        ({"app.php": "<?php require_once __DIR__ . '/config.php'; function main() { read_setting('APP_SECRET'); }\n",
          "config.php": "<?php function read_setting($name) { return getenv($name); }\n"}, "config.php"),
        ({"app.c": 'char *read_setting(const char *name);\nint main() { read_setting("APP_SECRET"); }\n',
          "config.c": '#include <stdlib.h>\nchar *read_setting(const char *name) { return getenv(name); }\n'}, "config.c"),
        ({"app.cpp": 'char *read_setting(const char *name);\nint main() { read_setting("APP_SECRET"); }\n',
          "config.cpp": '#include <cstdlib>\nchar *read_setting(const char *name) { return std::getenv(name); }\n'}, "config.cpp"),
        ({"App.cs": 'class App { void Main() { Config.ReadSetting("APP_SECRET"); } }\n',
          "Config.cs": 'static class Config { public static string ReadSetting(string name) => Environment.GetEnvironmentVariable(name); }\n'}, "Config.cs"),
        ({"App.swift": 'func main() { _ = readSetting("APP_SECRET") }\n',
          "Config.swift": 'func readSetting(_ name: String) -> String? { ProcessInfo.processInfo.environment[name] }\n'}, "Config.swift"),
    ],
)
def test_graph_resolves_indirect_environment_reads_across_supported_languages(tmp_path, files, sink_path):
    for relative, source in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    result = check_environment_variables(tmp_path)
    missing = [finding for finding in result["findings"] if finding["rule_id"] == "environment-variable-undeclared"]
    assert len(missing) == 1, (sink_path, result)
    assert missing[0]["path"] == sink_path
    assert "APP_SECRET" in missing[0]["message"]


def test_graph_does_not_guess_unresolved_helper_binding_and_reports_skip(tmp_path):
    (tmp_path / "app.rs").write_text(
        'mod config;\nfn main() { config::read_setting("APP_SECRET"); }\n', encoding="utf-8"
    )
    (tmp_path / "config.rs").write_text(
        'pub fn read_setting(name: &str) -> Option<String> { std::env::var(name).ok() }\n', encoding="utf-8"
    )
    result = check_environment_variables(tmp_path)
    assert result["findings"] == []
    assert any("no exact static key binding" in reason for reason in result["tools_skipped"])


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

    monkeypatch.setattr(environment_variable_scanner, "_MAX_FILES", 0)
    result = check_environment_variables(tmp_path)
    assert result["checked"] is True
    assert any("environment scan inventory limit" in reason for reason in result["tools_skipped"])


def test_environment_scan_reads_source_beyond_previous_per_file_cap(tmp_path):
    source = tmp_path / "settings.py"
    source.write_text(
        "# " + ("large source padding " * 20_000) + "\n"
        + 'import os\nvalue = os.getenv("LATE_ENV_KEY")\n',
        encoding="utf-8",
    )
    assert source.stat().st_size > 256_000

    result = check_environment_variables(tmp_path)

    assert [finding["rule_id"] for finding in result["findings"]] == [
        "environment-variable-undeclared"
    ]
    assert "LATE_ENV_KEY" in result["findings"][0]["message"]
    assert result["tools_skipped"] == []

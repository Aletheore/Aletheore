from aletheore.static_analysis.cli_docs_scanner import check_cli_docs


def test_cli_docs_finds_stale_options_and_commands_in_shell_fences(tmp_path):
    (tmp_path / "README.md").write_text(
        """# Commands

```bash
aletheore scan . --no-such-option
aletheore nonexistent .
```
""",
        encoding="utf-8",
    )
    result = check_cli_docs(tmp_path)
    assert result["checked"] is True
    assert {finding["rule_id"] for finding in result["findings"]} == {
        "cli-option-missing", "cli-command-missing",
    }
    assert {finding["line"] for finding in result["findings"]} == {4, 5}
    assert all(finding["hint"] is True for finding in result["findings"])


def test_cli_docs_accepts_current_flags_and_ignores_non_shell_fences(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "usage.md").write_text(
        """```sh
aletheore scan . --check-language-tools
```
```python
aletheore scan . --stale-from-python-example
```
""",
        encoding="utf-8",
    )
    assert check_cli_docs(tmp_path)["findings"] == []


def test_cli_docs_checks_parent_relative_python_module_invocation(tmp_path):
    (tmp_path / "README.md").write_text(
        "```console\n$ python -m aletheore scan . --old-flag\n```\n",
        encoding="utf-8",
    )
    result = check_cli_docs(tmp_path)
    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "cli-option-missing"


def test_cli_docs_accepts_global_help_and_version_options(tmp_path):
    (tmp_path / "README.md").write_text(
        "```sh\naletheore --help\naletheore --version\n```\n",
        encoding="utf-8",
    )
    assert check_cli_docs(tmp_path)["findings"] == []


def test_cli_docs_finds_stale_inline_markdown_commands(tmp_path):
    (tmp_path / "README.md").write_text(
        "Use `aletheore scan . --stale-inline-option` to scan this repository.\n"
        "The literal `aletheore scan . --check-language-tools` remains valid.\n",
        encoding="utf-8",
    )
    result = check_cli_docs(tmp_path)
    assert len(result["findings"]) == 1
    assert result["findings"][0]["rule_id"] == "cli-option-missing"
    assert result["findings"][0]["line"] == 1


def test_cli_docs_scans_large_document_to_find_stale_command(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "large.md").write_text(
        "x" * (512_000 + 1) + "\n```sh\naletheore scan . --stale-large-doc-option\n```\n",
        encoding="utf-8",
    )
    result = check_cli_docs(tmp_path)
    assert result["checked"] is True
    assert len(result["findings"]) == 1
    assert result["findings"][0]["path"] == "docs/large.md"

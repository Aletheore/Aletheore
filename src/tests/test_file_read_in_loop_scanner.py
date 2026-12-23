from pathlib import Path

from aletheore.static_analysis.file_read_in_loop_scanner import check_file_reads_in_loops


def test_native_file_read_in_loop_scans_python_javascript_go_and_rust(tmp_path):
    fixture_dir = Path(__file__).parent / "fixtures" / "semgrep"
    names = (
        "python-file-read-in-loop.py",
        "javascript-file-read-in-loop.js",
        "go-file-read-in-loop.go",
        "rust-file-read-in-loop.rs",
        "ruby-file-read-in-loop.rb",
    )
    for name in names:
        (tmp_path / name).write_bytes((fixture_dir / name).read_bytes())

    result = check_file_reads_in_loops(tmp_path)

    assert result["checked"] is True
    assert result["tools_skipped"] == []
    findings = {(item["rule_id"], item["path"], item["line"]) for item in result["findings"]}
    assert findings == {
        ("python-file-read-in-loop", "python-file-read-in-loop.py", 4),
        ("javascript-file-read-in-loop", "javascript-file-read-in-loop.js", 2),
        ("go-file-read-in-loop", "go-file-read-in-loop.go", 7),
        ("go-file-read-in-loop", "go-file-read-in-loop.go", 14),
        ("rust-file-read-in-loop", "rust-file-read-in-loop.rs", 3),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 2),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 7),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 16),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 19),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 22),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 26),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 30),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 33),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 36),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 39),
        ("ruby-file-read-in-loop", "ruby-file-read-in-loop.rb", 42),
    }
    assert all(item["cwe"] == ["CWE-400"] for item in result["findings"])


def test_native_scanner_handles_python_open_read_and_ignores_cached_read(tmp_path):
    (tmp_path / "worker.py").write_text(
        """from pathlib import Path

cached = Path(path).read_text()
for item in items:
    consume(cached, item)
for item in items:
    data = open(item.path).read()
    consume(data)
""",
        encoding="utf-8",
    )

    result = check_file_reads_in_loops(tmp_path)

    assert [(item["path"], item["line"]) for item in result["findings"]] == [("worker.py", 7)]


def test_native_scanner_does_not_report_reads_inside_deferred_functions(tmp_path):
    (tmp_path / "deferred.py").write_text(
        """for item in items:
    def later():
        return Path(item.path).read_text()
""",
        encoding="utf-8",
    )

    result = check_file_reads_in_loops(tmp_path)

    assert result["findings"] == []
